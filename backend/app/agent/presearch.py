"""Search the store's documents BEFORE the AI is asked, when the message is plainly about a store rule.

Why: without this, such a question costs two AI calls (one for the AI to ask for the search, one to answer), and the AI is
almost all of the waiting time. With it, the AI gets the question and the search result together and answers in one.

It changes nothing about what the AI may see or do: the same tool runs through the same executor, for the same project,
and the result is handed over as a normal tool answer (untrusted data). If the search finds nothing, nothing is added and
the AI works as before. Only the wording below starts it, so greetings and product searches are not slowed down.
"""

import json
import re
import uuid

from app.ai.types import ChatMessage, ToolCallRequest
from app.tools.context import ToolContext
from app.tools.executor import ToolExecution, execute_tool
from app.tools.registry import ToolRegistry

_TOOL = "search_knowledge"
_MAX_QUESTION = 300

# Store rules and information, in English, romanised Hindi and Hindi. Missing a word only means the old, slower route.
_ABOUT_A_RULE = re.compile(
    r"\b(returns?|returned|returning|refunds?|refunded|exchange[sd]?|replacement|warranty|guarantee|shipping|shipped|"
    r"deliver|delivers|delivery|dispatch|cancellation|cancel|payments?|cod|cash on delivery|emi|polic(?:y|ies)|"
    r"contact|customer care|support|timings?|opening hours|size guide|size chart|wapas|vapas|wapsi|vapsi)\b"
    r"|वापस|वापसी|रिफंड|रिफ़ंड|वारंटी|गारंटी|डिलीवरी|शिपिंग",
    re.IGNORECASE,
)


def about_a_store_rule(message: str) -> bool:
    return bool(_ABOUT_A_RULE.search(message))


def presearch(registry: ToolRegistry, context: ToolContext, message: str) -> tuple[list[ChatMessage], list[ToolExecution]]:
    """The messages to add after the customer's (empty if there is nothing to add) and the record of the search."""
    if _TOOL not in context.allowed_tools or not about_a_store_rule(message):
        return [], []
    arguments = json.dumps({"question": message.strip()[:_MAX_QUESTION]}, ensure_ascii=False)
    execution = execute_tool(registry, _TOOL, arguments, context)
    data = execution.result.data
    if not execution.result.ok or not (isinstance(data, dict) and data.get("snippets")):
        return [], []
    call = ToolCallRequest(id=f"backend_{uuid.uuid4().hex[:12]}", name=_TOOL, arguments=arguments)
    answer = json.dumps(execution.result.model_dump(mode="json"), ensure_ascii=False)
    return [
        ChatMessage("assistant", "", tool_calls=(call,)),
        ChatMessage("tool", answer, tool_call_id=call.id),
    ], [execution]
