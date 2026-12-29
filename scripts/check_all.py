"""One command that runs every check the project has (Phase 10, step 5). Host-independent: a CI service only has to call this.

    python scripts/check_all.py            run everything
    python scripts/check_all.py --quick    skip the slow checks (production image, frontend build, audits)
    python scripts/check_all.py --only backend-tests,secrets
    python scripts/check_all.py --list

Needs Docker (the backend runs in it; the database must be reachable through `docker compose`) and Node (frontend). Each check's full
output goes to `.check_logs/<name>.log` (git-ignored); the screen shows a one-line result per check and, for a failure, its last lines.
Exit code 0 only when every check that ran passed. Nothing here changes the project or its database; it builds and removes one
temporary image (`chatbot-backend-check`) for the production-image check.

Known, accepted audit findings are listed in ACCEPTED_BACKEND_ADVISORIES with the reason; anything new fails the audit.
"""

import argparse
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / ".check_logs"
FRONTEND = ROOT / "frontend"
IS_WINDOWS = os.name == "nt"

# orjson 3.13.0 (transitive via langsmith and langgraph-sdk, never imported by our code, no fixed release yet): docs/SECURITY.md.
ACCEPTED_BACKEND_ADVISORIES = ["PYSEC-2026-4403", "PYSEC-2026-4404", "PYSEC-2026-4405", "PYSEC-2026-4406"]

# The frontend builds without a sign-in service: its sign-in settings are only read while it serves requests.
BUILD_ENV: dict[str, str] = {}

SECRET_PATTERN = re.compile(
    r"AIza[0-9A-Za-z_-]{30,}|sk_live_[0-9A-Za-z]{10,}|pk_live_[0-9A-Za-z]{10,}|shpat_[0-9a-f]{20,}|shpss_[0-9a-f]{20,}"
    r"|nsk_live_[0-9A-Za-z]{10,}|napi_[0-9A-Za-z]{30,}|npg_[0-9A-Za-z]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY|AKIA[0-9A-Z]{16}|xox[baprs]-[0-9A-Za-z-]{10,}|ghp_[0-9A-Za-z]{30,}|lsv2_[0-9A-Za-z_]{20,}"
)
SKIP_SUFFIXES = {".png", ".jpg", ".ico", ".pdf", ".lock", ".woff", ".woff2"}


@dataclass
class Result:
    name: str
    ok: bool
    seconds: float
    detail: str = ""


def run(command: list[str], log: Path, *, cwd: Path = ROOT, env: dict[str, str] | None = None, timeout: int = 1800) -> tuple[bool, str]:
    LOGS.mkdir(exist_ok=True)
    try:
        done = subprocess.run(
            command, cwd=cwd, env={**os.environ, **(env or {})}, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
            shell=IS_WINDOWS and command[0] in ("npm", "npx"),
        )
    except FileNotFoundError:
        log.write_text(f"command not found: {command[0]}\n", encoding="utf-8")
        return False, f"command not found: {command[0]}"
    except subprocess.TimeoutExpired:
        log.write_text("timed out\n", encoding="utf-8")
        return False, "timed out"
    output = (done.stdout or "") + (done.stderr or "")
    log.write_text(output, encoding="utf-8", errors="replace")
    return done.returncode == 0, output


def tail(output: str, lines: int = 12) -> str:
    kept = [line for line in output.splitlines() if line.strip() and "dotenv" not in line]
    return "\n".join(kept[-lines:])


# ---------------------------------------------------------------- the checks (each returns (ok, detail))


def backend_tests(log: Path) -> tuple[bool, str]:
    # The development image can be older than uv.lock; install the locked PyJWT when it is missing (no effect on a fresh image).
    script = "python -c 'import jwt' 2>/dev/null || uv pip install -q pyjwt==2.15.1; python -m pytest -q -p no:cacheprovider"
    ok, out = run(["docker", "compose", "run", "--rm", "-T", "backend", "sh", "-c", script], log)
    summary = [line for line in out.splitlines() if re.search(r"\d+ (passed|failed)", line)]
    return ok, summary[-1] if summary else tail(out)


def migrations_current(log: Path) -> tuple[bool, str]:
    ok, out = run(["docker", "compose", "run", "--rm", "-T", "backend", "alembic", "check"], log)
    return ok, "database matches the models" if ok else tail(out)


def frontend_types(log: Path) -> tuple[bool, str]:
    # Next.js writes some types (LayoutProps and friends) itself. A fresh copy has none until they are generated.
    ok, out = run([str(FRONTEND / "node_modules" / ".bin" / ("next.cmd" if IS_WINDOWS else "next")), "typegen"], log, cwd=FRONTEND)
    if not ok:
        return False, tail(out)
    ok, out = run([str(FRONTEND / "node_modules" / ".bin" / ("tsc.cmd" if IS_WINDOWS else "tsc")), "--noEmit"], log, cwd=FRONTEND)
    return ok, "types are clean" if ok else tail(out)


def frontend_lint(log: Path) -> tuple[bool, str]:
    ok, out = run([str(FRONTEND / "node_modules" / ".bin" / ("eslint.cmd" if IS_WINDOWS else "eslint")), "src"], log, cwd=FRONTEND)
    return ok, "lint is clean" if ok else tail(out)


def frontend_build(log: Path) -> tuple[bool, str]:
    ok, out = run([str(FRONTEND / "node_modules" / ".bin" / ("next.cmd" if IS_WINDOWS else "next")), "build"], log, cwd=FRONTEND, env=BUILD_ENV)
    return ok, "production build succeeded" if ok else tail(out)


def production_image(log: Path) -> tuple[bool, str]:
    """Build the production image and prove it REFUSES to start with no settings (the start-up gate), then remove it."""
    tag = "chatbot-backend-check"
    ok, out = run(["docker", "build", "--target", "production", "-t", tag, str(ROOT / "backend")], log)
    if not ok:
        return False, tail(out)
    try:
        done = subprocess.run(
            ["docker", "run", "--rm", "--name", tag + "-run", "-e", "POSTGRES_PASSWORD=x", tag],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, cwd=ROOT,
        )
        text = (done.stdout or "") + (done.stderr or "")
        with log.open("a", encoding="utf-8", errors="replace") as handle:
            handle.write("\n--- run with no settings ---\n" + text)
        refused = done.returncode == 1 and "Refusing to start" in text
        return refused, "production image builds and refuses to start with no settings" if refused else "the image started without safe settings!\n" + tail(text)
    except subprocess.TimeoutExpired:
        return False, "the image kept running with no settings (it must exit at once)"
    finally:
        subprocess.run(["docker", "stop", tag + "-run"], capture_output=True, cwd=ROOT)  # only the container this check started
        subprocess.run(["docker", "rmi", "-f", tag], capture_output=True, cwd=ROOT)


def backend_audit(log: Path) -> tuple[bool, str]:
    ignores = " ".join(f"--ignore-vuln {v}" for v in ACCEPTED_BACKEND_ADVISORIES)
    script = (
        "uv pip install -q pip-audit && uv export --no-hashes --no-emit-project 2>/dev/null > /tmp/req.txt && "
        f"pip-audit -r /tmp/req.txt --no-deps --disable-pip {ignores}"
    )
    ok, out = run(["docker", "compose", "run", "--rm", "-T", "backend", "sh", "-c", script], log)
    return ok, "no new advisories (accepted ones are listed in this script)" if ok else tail(out)


def frontend_audit(log: Path) -> tuple[bool, str]:
    ok, out = run(["npm", "audit", "--omit=dev", "--audit-level=high"], log, cwd=FRONTEND)
    return ok, "no high-severity advisories in shipped packages" if ok else tail(out)


def abuse_words(log: Path) -> tuple[bool, str]:
    ok, out = run([sys.executable, str(ROOT / "scripts" / "sync_abuse_words.py"), "--check"], log)
    return ok, out.strip()


def secrets(log: Path) -> tuple[bool, str]:
    listing = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], capture_output=True, text=True, cwd=ROOT)
    findings = []
    for name in listing.stdout.splitlines():
        path = ROOT / name
        if path.suffix in SKIP_SUFFIXES or "node_modules" in name or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if "tests/" in name.replace("\\", "/"):
            text = "\n".join(line for line in text.splitlines() if "AIza-test" not in line)  # obvious fakes in tests
        if SECRET_PATTERN.search(text):
            findings.append(name)
    log.write_text("\n".join(findings) or "clean\n", encoding="utf-8")
    return not findings, "no keys or private keys in tracked or unignored files" if not findings else "possible secrets in: " + ", ".join(findings)


@dataclass
class Check:
    name: str
    fn: object
    slow: bool = False


CHECKS = [
    Check("secrets", secrets),
    Check("abuse-words", abuse_words),
    Check("frontend-types", frontend_types),
    Check("frontend-lint", frontend_lint),
    Check("backend-tests", backend_tests),
    Check("migrations-current", migrations_current),
    Check("frontend-build", frontend_build, slow=True),
    Check("production-image", production_image, slow=True),
    Check("backend-audit", backend_audit, slow=True),
    Check("frontend-audit", frontend_audit, slow=True),
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run every project check.")
    parser.add_argument("--quick", action="store_true", help="skip the slow checks")
    parser.add_argument("--only", help="comma-separated check names")
    parser.add_argument("--list", action="store_true", help="list the checks and exit")
    args = parser.parse_args(argv)

    if args.list:
        for check in CHECKS:
            print(f"{check.name}{'  (slow)' if check.slow else ''}")
        return 0
    wanted = {name.strip() for name in args.only.split(",")} if args.only else None
    unknown = (wanted or set()) - {c.name for c in CHECKS}
    if unknown:
        print("Unknown check:", ", ".join(sorted(unknown)))
        return 2

    LOGS.mkdir(exist_ok=True)
    results: list[Result] = []
    for check in CHECKS:
        if (wanted and check.name not in wanted) or (not wanted and args.quick and check.slow):
            continue
        print(f"... {check.name}", flush=True)
        started = time.time()
        try:
            ok, detail = check.fn(LOGS / f"{check.name}.log")
        except Exception as error:  # a broken check is a failed check, never a silent pass
            ok, detail = False, f"the check itself crashed: {type(error).__name__}: {error}"
        results.append(Result(check.name, ok, time.time() - started, detail))
        print(f"{'PASS' if ok else 'FAIL'}  {check.name}  ({results[-1].seconds:.0f}s)  {detail if ok else ''}".rstrip(), flush=True)
        if not ok:
            print("\n".join("      " + line for line in detail.splitlines()), flush=True)

    failed = [r for r in results if not r.ok]
    print(f"\n{len(results) - len(failed)} of {len(results)} checks passed." + (f" Failed: {', '.join(r.name for r in failed)}. Logs: {LOGS}" if failed else ""))
    return 1 if failed or not results else 0


if __name__ == "__main__":
    sys.exit(main())
