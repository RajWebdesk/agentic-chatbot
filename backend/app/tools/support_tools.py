"""request_human_help: the customer asks for a person (Phase 9, task 9.10). Writes our own data only."""

from typing import Any

from app.tools.context import ToolContext
from app.tools.errors import ToolNotFoundError
from app.tools.schemas import RequestHumanHelpArgs


def request_human_help(args: RequestHumanHelpArgs, context: ToolContext) -> dict[str, Any]:
    if context.session_id is None:
        raise ToolNotFoundError("A support request cannot be made in this chat. Tell the customer to contact the store directly.")
    ticket = context.support.request_help(context.project_id, context.session_id, args.reason)
    return {
        "request_recorded": True,
        "request_id": str(ticket.request_id),
        "already_open": ticket.already_open,
        "note": (
            "The store's team can now see this request in their dashboard. Say only that: the team has been asked to follow "
            "up. Do not promise a time, a reply by email or phone, a refund or any outcome, because you do not know them. If "
            "the customer needs something urgently, suggest they contact the store directly as well."
        ),
    }
