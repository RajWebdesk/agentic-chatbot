"""The agent loop: ask the AI, run the tools it requests, feed back the results, repeat.

Built with LangGraph as a tiny graph of three steps:

        START -> call_model --(no tools wanted)-----------------> END
                    ^   |
                    |   +--(tools wanted, rounds left)--> run_tools --+
                    +-----------------------------------------------+
                    |
                    +--(tools wanted, no rounds left)--> wrap_up ----> END

Rules the loop enforces, whatever the AI does:
  * Every tool request goes through the safe executor (permission, validation, time limit).
  * Every request is answered, even refused ones, because the AI provider rejects a
    conversation with an unanswered tool request.
  * The AI gets a limited number of tool rounds and a limited number of tools per round.
  * If the AI keeps asking after the limit, it is told to answer with what it has; if that
    fails too, the customer gets a fixed, honest fallback message.
  * AI failures (timeout, outage) are NOT hidden: they propagate, and nothing from the
    turn is saved, so the customer can safely retry.
"""

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.ai.base import AIService
from app.ai.types import ChatMessage, TokenUsage, ToolCallRequest
from app.config import settings
from app.tools.context import ToolContext
from app.tools.executor import ToolExecution, execute_tool
from app.tools.registry import ToolRegistry
from app.tools.schemas import ErrorCode, ToolResult

logger = logging.getLogger(__name__)

FALLBACK_TEXT = (
    "I'm sorry, I couldn't finish looking that up. Could you try asking in a different way, "
    "or ask about one thing at a time?"
)
_LIMIT_REACHED_NOTE = (
    "You have used all the lookups you are allowed for this question. Do not ask for any "
    "more tools. Answer the customer now using only what the tools already returned. If "
    "that is not enough, say so honestly and suggest what they could ask next."
)
_MAX_RECORDED_ARGUMENT_CHARS = 2000


class AgentState(TypedDict):
    messages: list[ChatMessage]
    pending_calls: list[ToolCallRequest]  # tool requests waiting to be run
    executions: list[ToolExecution]
    rounds: int  # tool rounds completed
    model_calls: int
    input_tokens: int
    output_tokens: int
    text: str | None  # the final answer, once there is one
    stopped_early: bool  # True if the round limit cut the loop short
    truncated: bool  # True if the final AI reply was cut off by the length limit


@dataclass(frozen=True)
class AgentResult:
    text: str
    executions: tuple[ToolExecution, ...]  # every tool request and what came of it, in order
    model_calls: int
    usage: TokenUsage | None
    stopped_early: bool
    truncated: bool


def _tool_message(call: ToolCallRequest, result: ToolResult) -> ChatMessage:
    return ChatMessage(
        role="tool",
        content=json.dumps(result.model_dump(mode="json"), ensure_ascii=False),
        tool_call_id=call.id,
    )


def _refused(call: ToolCallRequest, message: str) -> ToolExecution:
    """A record for a request we answered with an error without running anything."""
    return ToolExecution(
        tool_name=call.name.replace("\x00", "")[:100],
        arguments=call.arguments[:_MAX_RECORDED_ARGUMENT_CHARS].replace("\x00", ""),
        result=ToolResult.failure(ErrorCode.INVALID_ARGUMENTS, message),
        duration_ms=0,
    )


def build_agent_graph(ai: AIService, registry: ToolRegistry, context: ToolContext) -> Any:
    """Build the loop for ONE request. `context` carries the trusted project, so every tool
    run by this graph can only ever reach that project's data."""
    tool_definitions = registry.definitions(context.allowed_tools)
    max_rounds = settings.agent_max_tool_rounds
    max_calls = settings.agent_max_calls_per_round

    def call_model(state: AgentState) -> dict[str, Any]:
        response = ai.generate(state["messages"], tool_definitions)
        usage = response.usage
        assistant = ChatMessage("assistant", response.text or "", tool_calls=response.tool_calls)
        return {
            "messages": [*state["messages"], assistant],
            "pending_calls": list(response.tool_calls),
            "text": None if response.tool_calls else response.text,
            "truncated": response.truncated,
            "model_calls": state["model_calls"] + 1,
            "input_tokens": state["input_tokens"] + (usage.input_tokens if usage else 0),
            "output_tokens": state["output_tokens"] + (usage.output_tokens if usage else 0),
        }

    def after_model(state: AgentState) -> str:
        if not state["pending_calls"]:
            return END
        return "run_tools" if state["rounds"] < max_rounds else "wrap_up"

    def run_tools(state: AgentState) -> dict[str, Any]:
        messages = list(state["messages"])
        executions = list(state["executions"])
        for position, call in enumerate(state["pending_calls"]):
            if position >= max_calls:
                execution = _refused(
                    call, "Too many tools were requested at once. Ask again with fewer."
                )
            else:
                execution = execute_tool(registry, call.name, call.arguments, context)
            executions.append(execution)
            messages.append(_tool_message(call, execution.result))
        return {
            "messages": messages,
            "executions": executions,
            "pending_calls": [],
            "rounds": state["rounds"] + 1,
        }

    def wrap_up(state: AgentState) -> dict[str, Any]:
        """The AI wants more tools but has used its rounds: make it answer with what it has."""
        messages = list(state["messages"])
        executions = list(state["executions"])
        for call in state["pending_calls"]:
            execution = _refused(call, "No more lookups are allowed for this question.")
            executions.append(execution)
            messages.append(_tool_message(call, execution.result))
        messages.append(ChatMessage("system", _LIMIT_REACHED_NOTE))

        text: str | None = None
        truncated = state["truncated"]
        usage_in, usage_out = state["input_tokens"], state["output_tokens"]
        # No tools are offered now, so a well-behaved AI can only answer in text.
        response = ai.generate(messages, ())
        if response.usage:
            usage_in += response.usage.input_tokens
            usage_out += response.usage.output_tokens
        if response.text and not response.tool_calls:
            text, truncated = response.text, response.truncated
        else:
            logger.warning("AI would not answer after the tool limit; using the fallback text")
        return {
            "messages": messages,
            "executions": executions,
            "pending_calls": [],
            "text": text or FALLBACK_TEXT,
            "truncated": truncated,
            "stopped_early": True,
            "model_calls": state["model_calls"] + 1,
            "input_tokens": usage_in,
            "output_tokens": usage_out,
        }

    graph = StateGraph(AgentState)
    graph.add_node("call_model", call_model)
    graph.add_node("run_tools", run_tools)
    graph.add_node("wrap_up", wrap_up)
    graph.add_edge(START, "call_model")
    graph.add_conditional_edges("call_model", after_model, ["run_tools", "wrap_up", END])
    graph.add_edge("run_tools", "call_model")
    graph.add_edge("wrap_up", END)
    return graph.compile()


def run_agent(
    ai: AIService,
    registry: ToolRegistry,
    context: ToolContext,
    history: Sequence[ChatMessage],
    user_message: str,
    *,
    system_prompt: str,
) -> AgentResult:
    """Answer one customer message, using tools when the AI asks for them.

    `history` holds earlier user and assistant messages (text only). May raise a subclass of
    AIServiceError if the AI fails; nothing is saved by this function either way.
    """
    start: AgentState = {
        "messages": [
            ChatMessage("system", system_prompt),
            *history,
            ChatMessage("user", user_message),
        ],
        "pending_calls": [],
        "executions": [],
        "rounds": 0,
        "model_calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "text": None,
        "stopped_early": False,
        "truncated": False,
    }
    # Each round is at most two graph steps; the limit is generous so it can never be hit
    # by our own loop, only by a bug.
    final = build_agent_graph(ai, registry, context).invoke(
        start, config={"recursion_limit": 2 * (settings.agent_max_tool_rounds + 3) + 4}
    )

    usage = None
    if final["input_tokens"] or final["output_tokens"]:
        usage = TokenUsage(final["input_tokens"], final["output_tokens"])
    return AgentResult(
        text=final["text"] or FALLBACK_TEXT,
        executions=tuple(final["executions"]),
        model_calls=final["model_calls"],
        usage=usage,
        stopped_early=final["stopped_early"],
        truncated=final["truncated"],
    )
