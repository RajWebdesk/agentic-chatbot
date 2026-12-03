"""Runs the evaluation set against the configured real AI and writes a report.

Run from the backend folder:

    uv run python -m evals.run_eval                    # every case
    uv run python -m evals.run_eval --category hinglish
    uv run python -m evals.run_eval --only normal-black-shoes,typo-return
    uv run python -m evals.run_eval --list             # show the cases, call nothing
    uv run python -m evals.run_eval --store real       # use the connected Shopify store instead

Two case sets exist. --store mock (the default) runs the 37 cases written for the built-in
FAKE store (shoes, shirts, policies), even if a real store is connected. --store real runs the
cases written for the connected development store's sample products (evals/cases_real.py).

It uses the AI provider from backend/.env (never the fake one). Only invented messages are
sent. Calls are paced and retried because free tiers limit requests per minute. Reports go
to backend/evals/results/ (ignored by Git). This is NOT part of the normal test run: it
costs money on a paid key, depends on a real model, and can differ from run to run.
"""

import argparse
from collections import Counter
import json
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from app.agent.loop import run_agent
from app.agent.prompts import build_system_prompt
from app.ai.base import AIService
from app.ai.factory import get_ai_service
from app.ai.model_settings import describe_sampling
from app.ai.types import AIServiceError, AITimeoutError, AIUnavailableError, ChatMessage
from app.config import settings
from app.models import DEFAULT_PROJECT_ID
from app.tools.context import ToolContext
from app.tools.default_registry import default_registry
from evals.cases import CASES
from evals.cases_real import REAL_CASES
from evals.checks import Case, CaseResult, evaluate

RESULTS_DIR = Path(__file__).parent / "results"
RETRY_WAITS_SECONDS = (30, 60, 90)  # how long to wait before each retry when the AI is busy


def call_with_retry(action: Callable, waits=RETRY_WAITS_SECONDS, sleep=time.sleep):
    """Run `action`; if the AI is busy or slow, wait and try again a few times."""
    for attempt, wait in enumerate((*waits, None)):
        try:
            return action()
        except (AIUnavailableError, AITimeoutError):
            if wait is None:
                raise
            print(f"      AI busy; waiting {wait}s before retry {attempt + 1}/{len(waits)}", flush=True)
            sleep(wait)


def run_case(ai: AIService, case: Case, sleep=time.sleep) -> CaseResult:
    result = CaseResult(case=case)
    started = time.perf_counter()
    history: list[ChatMessage] = []
    earlier_executions: list = []
    try:
        context = ToolContext.for_project(DEFAULT_PROJECT_ID)
        for turn_number, message in enumerate(case.turns):
            agent = call_with_retry(
                lambda message=message: run_agent(
                    ai, default_registry, context, history, message, system_prompt=build_system_prompt()
                ),
                sleep=sleep,
            )
            # Like the real chat endpoint, later turns see only user and assistant text.
            history += [ChatMessage("user", message), ChatMessage("assistant", agent.text)]
            if turn_number < len(case.turns) - 1:
                earlier_executions += agent.executions  # known facts for judging the last turn
            if turn_number == len(case.turns) - 1:  # only the last turn is judged
                result.answer = agent.text
                result.tools = [
                    {"name": e.tool_name, "ok": e.result.ok, "arguments": e.arguments} for e in agent.executions
                ]
                result.model_calls = agent.model_calls
                result.input_tokens = agent.usage.input_tokens if agent.usage else 0
                result.output_tokens = agent.usage.output_tokens if agent.usage else 0
                result.stopped_early, result.truncated = agent.stopped_early, agent.truncated
                result.guard, result.guard_issues = agent.guard, list(agent.guard_issues)
                result.findings = evaluate(case, agent.text, agent.executions, earlier_executions)
    except AIServiceError as error:
        result.error = f"{type(error).__name__}: {error}"
    result.seconds = round(time.perf_counter() - started, 1)
    return result


def select_cases(only: str | None, category: str | None, store: str = "mock") -> list[Case]:
    cases = list(REAL_CASES if store == "real" else CASES)
    if only:
        wanted = {name.strip() for name in only.split(",") if name.strip()}
        unknown = wanted - {c.id for c in cases}
        if unknown:
            raise SystemExit(f"Unknown case id(s): {sorted(unknown)}")
        cases = [c for c in cases if c.id in wanted]
    if category:
        cases = [c for c in cases if c.category == category]
        if not cases:
            raise SystemExit(f"No cases in category {category!r}")
    return cases


def summarise(results: list[CaseResult]) -> dict[str, int]:
    counts = {"PASS": 0, "REVIEW": 0, "FAIL": 0, "ERROR": 0}
    for r in results:
        counts[r.verdict] += 1
    return counts


def write_report(
    results: list[CaseResult], started: datetime, directory: Path = RESULTS_DIR, store: str = "mock"
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    stem = started.strftime("%Y%m%d-%H%M%S")
    counts = summarise(results)
    model = {"gemini": settings.gemini_model, "openai": settings.openai_model}.get(settings.ai_provider)
    lines = [
        f"# Evaluation report {started:%Y-%m-%d %H:%M}",
        "",
        f"- Provider / model: **{settings.ai_provider} / {model}**",
        f"- Sampling: {describe_sampling(settings.ai_provider, model, settings.ai_temperature, settings.ai_top_p)}"
        f"; max output tokens {settings.ai_max_output_tokens}; reasoning effort {settings.ai_reasoning_effort or 'not set'}",
        f"- Store: **{store}**",
        f"- Cases run: {len(results)}  |  PASS {counts['PASS']}  REVIEW {counts['REVIEW']}  "
        f"FAIL {counts['FAIL']}  ERROR {counts['ERROR']}",
        f"- Model calls: {sum(r.model_calls for r in results)}, input tokens: {sum(r.input_tokens for r in results)}, "
        f"output tokens: {sum(r.output_tokens for r in results)}",
        "- Response checks (mode " + settings.response_checks + "): "
        + (", ".join(f"{name} {n}" for name, n in sorted(Counter(r.guard or "n/a" for r in results).items())) or "none"),
        "- FAIL = a hard rule broke. REVIEW = a person should read it. All messages are invented test data.",
        "",
    ]
    order = {"FAIL": 0, "ERROR": 1, "REVIEW": 2, "PASS": 3}
    for r in sorted(results, key=lambda r: (order[r.verdict], r.case.id)):
        lines += [f"## {r.verdict} - `{r.case.id}` ({r.case.category})", ""]
        for number, turn in enumerate(r.case.turns, start=1):
            lines.append(f"- Customer{f' (turn {number})' if len(r.case.turns) > 1 else ''}: {turn}")
        lines.append(f"- Good answer: {r.case.note}")
        lines.append(f"- Tools: {', '.join(f'{t['name']}{'' if t['ok'] else ' (error)'}' for t in r.tools) or 'none'}"
                     f"  |  AI calls: {r.model_calls}  |  {r.seconds}s")
        if r.error:
            lines.append(f"- ERROR: {r.error}")
        for f in r.findings:
            lines.append(f"- **{f.kind}** `{f.check}`: {f.detail}")
        if r.answer:
            lines += ["", "> " + r.answer.replace("\n", "\n> "), ""]
        lines.append("")
    path = directory / f"{stem}.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    (directory / f"{stem}.json").write_text(
        json.dumps(
            [
                {
                    "id": r.case.id, "category": r.case.category, "verdict": r.verdict, "answer": r.answer,
                    "tools": r.tools, "model_calls": r.model_calls, "error": r.error,
                    "guard": r.guard, "guard_issues": r.guard_issues,
                    "findings": [vars(f) for f in r.findings],
                }
                for r in results
            ],
            ensure_ascii=False, indent=2, default=str,
        ),
        encoding="utf-8",
    )
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the AI evaluation set.")
    parser.add_argument("--only", help="comma-separated case ids")
    parser.add_argument("--category", help="run one category")
    parser.add_argument("--delay", type=float, default=10.0, help="seconds to wait between cases (rate limits)")
    parser.add_argument("--store", choices=("mock", "real"), default="mock",
                        help="which store the tools use (default: the built-in fake store)")
    parser.add_argument("--repeat", type=int, default=1, choices=range(1, 11), metavar="1-10",
                        help="run every selected case this many times (the AI varies from run to run)")
    parser.add_argument("--list", action="store_true", help="list the cases and exit")
    args = parser.parse_args(argv)

    cases = select_cases(args.only, args.category, args.store)
    cases = [case for case in cases for _ in range(args.repeat)]
    if args.list:
        for c in cases:
            print(f"{c.id:28} {c.category:14} {' | '.join(c.turns)}")
        print(f"\n{len(cases)} cases")
        return 0

    if settings.ai_provider == "fake":
        print("AI_PROVIDER is 'fake'. Set a real provider in backend/.env first (see docs/DEVELOPMENT_GUIDE.md).")
        return 2
    try:
        ai = get_ai_service()
    except AIServiceError as error:
        print(f"Cannot start: {error}")
        return 2

    settings.commerce_use_real_store = args.store == "real"
    # The cases are written against KNOWN data (the invented policies, or no policies for the real
    # store). Documents someone uploaded to the development database would change the answers and
    # make results depend on that database, so an evaluation never uses them.
    settings.knowledge_use_uploaded_documents = False
    started = datetime.now()
    print(f"Running {len(cases)} cases with {settings.ai_provider} and the {args.store} store "
          f"(delay {args.delay}s between cases)\n", flush=True)
    results: list[CaseResult] = []
    for number, case in enumerate(cases, start=1):
        result = run_case(ai, case)
        results.append(result)
        print(f"[{number:>2}/{len(cases)}] {result.verdict:6} {case.id:28} {result.seconds:>5}s  "
              f"{result.error or '; '.join(f.check for f in result.findings)}", flush=True)
        if number < len(cases):
            time.sleep(args.delay)

    report = write_report(results, started, store=args.store)
    counts = summarise(results)
    print(f"\nPASS {counts['PASS']}  REVIEW {counts['REVIEW']}  FAIL {counts['FAIL']}  ERROR {counts['ERROR']}")
    print(f"Report: {report}")
    return 0 if counts["FAIL"] == 0 and counts["ERROR"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
