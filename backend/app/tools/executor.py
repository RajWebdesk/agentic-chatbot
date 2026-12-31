"""Runs a tool request from the AI, safely.

Every request goes through the same gates, in this order:
  1. Is the tool allowed for THIS project?        (otherwise: not_allowed)
  2. Are the arguments valid JSON and not huge?    (otherwise: invalid_arguments)
  3. Do they match the tool's schema exactly?      (otherwise: invalid_arguments)
  4. Run the tool with a time limit.               (timeout / unavailable / internal)
  5. Is the answer a sensible size?                (otherwise: invalid_arguments)

Whatever happens, the caller gets a ToolExecution holding a ToolResult: this function never
raises, and the messages inside never contain secrets or internal details. The AI is told
what went wrong in safe words so it can correct itself or explain honestly to the customer.
"""

import json
import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from app.ai.types import AIServiceError
from app.commerce.adapter import (
    CartRefusedError,
    CommerceError,
    StoreNotConnectedError,
    StoreUnavailableError,
    UnsupportedCapabilityError,
)
from app.config import settings
from app.tools.context import ToolContext
from app.order_verification import OrderLookupLimitedError
from app.tools.errors import ToolNotFoundError
from app.tools.registry import ToolRegistry
from app.tools.schemas import ErrorCode, ToolResult

logger = logging.getLogger(__name__)

# A fixed number of worker threads bounds how many tools run at once. Each project may hold only a few of them
# (TOOL_MAX_CONCURRENT_PER_PROJECT), so a store that answers very slowly slows down its own project and no other.
_POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="tool")
_SLOTS = threading.Condition()
_IN_USE: dict[uuid.UUID, int] = {}
_MAX_SLOT_WAIT_SECONDS = 2.0

_UNCONFIRMED = (
    "The store did not confirm the change: it may or may not have been made. Do not repeat it. Check the cart first, "
    "and tell the customer it is not confirmed and to look at their cart."
)


def _take_slot(project_id: uuid.UUID, wait_seconds: float) -> bool:
    limit = settings.tool_max_concurrent_per_project
    with _SLOTS:
        if limit and not _SLOTS.wait_for(lambda: _IN_USE.get(project_id, 0) < limit, timeout=wait_seconds):
            return False
        _IN_USE[project_id] = _IN_USE.get(project_id, 0) + 1
        return True


def _free_slot(project_id: uuid.UUID) -> None:
    with _SLOTS:
        left = _IN_USE.get(project_id, 1) - 1
        if left > 0:
            _IN_USE[project_id] = left
        else:
            _IN_USE.pop(project_id, None)
        _SLOTS.notify_all()

_MAX_RECORDED_NAME_CHARS = 100
_MAX_RECORDED_RAW_ARGUMENT_CHARS = 2000
_MAX_VALIDATION_MESSAGE_CHARS = 500
REDACTED = "[redacted]"  # stored instead of arguments that hold a customer's contact details


@dataclass(frozen=True)
class ToolExecution:
    """Everything worth recording about one tool request (stored in tool_calls, Step E)."""

    tool_name: str
    arguments: Any  # the parsed JSON object when possible, otherwise shortened raw text
    result: ToolResult
    duration_ms: int


def clean_for_storage(value: Any) -> Any:
    """Remove NUL characters (PostgreSQL cannot store them) from anything JSON-like."""
    try:
        text = json.dumps(value, ensure_ascii=True, default=str)
    except (TypeError, ValueError, RecursionError):
        return str(value)[:_MAX_RECORDED_RAW_ARGUMENT_CHARS].replace("\x00", "")
    return json.loads(text.replace("\\u0000", ""))


def _parse_arguments(raw: str | dict[str, Any] | None) -> tuple[dict[str, Any] | None, str | None]:
    """Return (arguments, problem). Exactly one of them is None."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return {}, None
    if isinstance(raw, dict):
        parsed: Any = raw
    else:
        if len(raw) > settings.tool_max_arguments_chars:
            return None, "The arguments are too long."
        try:
            parsed = json.loads(raw)
        except (ValueError, RecursionError):
            return None, "The arguments must be valid JSON."
    if not isinstance(parsed, dict):
        return None, "The arguments must be a JSON object."
    try:
        if len(json.dumps(parsed)) > settings.tool_max_arguments_chars:
            return None, "The arguments are too long."
    except (TypeError, ValueError, RecursionError):
        return None, "The arguments must be valid JSON."
    return parsed, None


def _describe_validation_error(error: ValidationError) -> str:
    """Field names and reasons only. The values the AI sent are NOT repeated."""
    parts = []
    for item in error.errors(include_url=False, include_context=False, include_input=False):
        field_name = ".".join(str(p) for p in item["loc"]) or "arguments"
        parts.append(f"{field_name}: {item['msg']}")
    return ("Invalid arguments. " + "; ".join(parts))[:_MAX_VALIDATION_MESSAGE_CHARS]


def execute_tool(
    registry: ToolRegistry,
    name: str,
    raw_arguments: str | dict[str, Any] | None,
    context: ToolContext,
    *,
    timeout_seconds: float | None = None,
) -> ToolExecution:
    started = time.perf_counter()
    recorded_name = str(name).replace("\x00", "")[:_MAX_RECORDED_NAME_CHARS]
    recorded_arguments: Any = None
    tool = registry.get(name) if isinstance(name, str) else None

    def finish(result: ToolResult) -> ToolExecution:
        duration_ms = int((time.perf_counter() - started) * 1000)
        logger.info(
            "tool=%s ok=%s code=%s ms=%d",
            tool.name if tool else "unknown",
            result.ok,
            result.error.code.value if result.error else "-",
            duration_ms,
        )
        return ToolExecution(
            tool_name=recorded_name,
            arguments=recorded_arguments,
            result=result,
            duration_ms=duration_ms,
        )

    # Gate 1: permission. An unknown tool and a forbidden tool get the same answer, so
    # nobody can use this to discover which tools exist.
    if tool is None or tool.name not in context.allowed_tools:
        return finish(ToolResult.failure(ErrorCode.NOT_ALLOWED, "That tool is not available."))

    # Gates 2 and 3: arguments.
    arguments, problem = _parse_arguments(raw_arguments)
    raw_text = raw_arguments if isinstance(raw_arguments, str) else None
    if arguments is None:
        recorded_arguments = REDACTED if tool.redact else (raw_text or "")[:_MAX_RECORDED_RAW_ARGUMENT_CHARS].replace("\x00", "")
        return finish(ToolResult.failure(ErrorCode.INVALID_ARGUMENTS, problem or "Invalid arguments."))
    recorded_arguments = clean_for_storage(tool.redact(arguments) if tool.redact else arguments)
    try:
        validated = tool.args_model.model_validate(arguments)
    except ValidationError as error:
        return finish(ToolResult.failure(ErrorCode.INVALID_ARGUMENTS, _describe_validation_error(error)))

    # Gate 4: run, with a time limit and only when this project has a free worker.
    limit_seconds = timeout_seconds or tool.timeout_seconds or settings.tool_timeout_seconds
    project_id = context.project_id
    if not _take_slot(project_id, min(limit_seconds, _MAX_SLOT_WAIT_SECONDS)):
        return finish(ToolResult.failure(ErrorCode.UNAVAILABLE, "The store is busy right now."))
    future = _POOL.submit(tool.handler, validated, context)
    # The slot is given back when the tool really ends, so a tool left running after a time-out still counts.
    future.add_done_callback(lambda _done: _free_slot(project_id))
    try:
        data = future.result(timeout=limit_seconds)
    except FutureTimeoutError:
        never_started = future.cancel()  # a running tool is left to finish
        unknown = tool.changes_state and not never_started
        return finish(ToolResult.failure(ErrorCode.TIMEOUT, _UNCONFIRMED if unknown else "The lookup took too long."))
    except OrderLookupLimitedError as error:
        return finish(ToolResult.failure(ErrorCode.RATE_LIMITED, str(error)))
    except ToolNotFoundError as error:
        return finish(ToolResult.failure(ErrorCode.NOT_FOUND, str(error)))
    except AIServiceError as error:
        logger.warning("tool %s could not use the AI (%s)", tool.name, type(error).__name__)
        return finish(ToolResult.failure(ErrorCode.UNAVAILABLE, "That search is not available right now."))
    except CartRefusedError as error:
        return finish(ToolResult.failure(ErrorCode.REFUSED, str(error)))
    except UnsupportedCapabilityError as error:
        return finish(ToolResult.failure(ErrorCode.UNSUPPORTED, str(error)))
    except StoreNotConnectedError:
        return finish(
            ToolResult.failure(ErrorCode.STORE_NOT_CONNECTED, "This store is not connected yet.")
        )
    except StoreUnavailableError:
        return finish(
            ToolResult.failure(
                ErrorCode.UNAVAILABLE, _UNCONFIRMED if tool.changes_state else "The store could not be reached right now."
            )
        )
    except CommerceError:
        return finish(ToolResult.failure(ErrorCode.UNAVAILABLE, "The store could not answer right now."))
    except Exception:
        # A bug in a tool. Log the details here; tell the AI nothing specific.
        logger.exception("Tool %s failed unexpectedly", tool.name)
        return finish(ToolResult.failure(ErrorCode.INTERNAL, "The lookup failed unexpectedly."))

    # Gate 5: the answer must be plain data of a sensible size.
    try:
        size = len(json.dumps(data, ensure_ascii=False))
    except (TypeError, ValueError):
        logger.error("Tool %s returned data that is not JSON", tool.name)
        return finish(ToolResult.failure(ErrorCode.INTERNAL, "The lookup failed unexpectedly."))
    if size > settings.tool_max_result_chars:
        return finish(
            ToolResult.failure(
                ErrorCode.INVALID_ARGUMENTS,
                "The result was too large. Ask for fewer items or add more specific filters.",
            )
        )
    return finish(ToolResult.success(data))
