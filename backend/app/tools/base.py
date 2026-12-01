"""What a tool is."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from app.tools.context import ToolContext

# A handler receives validated arguments and the trusted context, and returns plain data.
# It may raise store errors (see app/commerce/adapter.py); the executor turns them into
# safe ToolResult errors, so handlers need no try/except of their own.
ToolHandler = Callable[[Any, ToolContext], dict[str, Any]]


@dataclass(frozen=True)
class Tool:
    name: str
    # Written for the AI: when to use the tool and what comes back.
    description: str
    args_model: type[BaseModel]
    handler: ToolHandler
