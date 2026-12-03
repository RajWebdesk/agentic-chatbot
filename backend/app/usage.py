"""Recording and summarising what each assistant reply used (Scope V2 section 11, plan task 3.15).

One `UsageRecord` is saved with every reply, in the same transaction as the reply itself, so a reply and its usage
exist together or not at all (a failed turn saves nothing, like everything else). It records AI requests, tokens,
tools, time and what the response check did. The cost is an ESTIMATE, and only when the owner has entered the model's
prices (`AI_INPUT_PRICE_PER_MILLION_TOKENS`, `AI_OUTPUT_PRICE_PER_MILLION_TOKENS`): prices change and differ by plan,
so they are never guessed. Without them the cost is left empty.

`usage_summary` adds the records of ONE project up (the dashboard's usage view will use it, Phase 7).
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import USAGE_GUARD_STATES, UsageRecord


def estimate_cost_micros(
    input_tokens: int,
    output_tokens: int,
    input_price_per_million: float | None,
    output_price_per_million: float | None,
) -> int | None:
    """Millionths of a US dollar, or None when a price is not set.

    A price is dollars per million tokens, so `tokens x price` is already in millionths of a dollar.
    """
    if input_price_per_million is None or output_price_per_million is None:
        return None
    return round(input_tokens * input_price_per_million + output_tokens * output_price_per_million)


def current_model_name() -> tuple[str, str]:
    """(provider, model) as configured: what the usage record says was used."""
    provider = settings.ai_provider
    model = {"gemini": settings.gemini_model, "openai": settings.openai_model}.get(provider) or provider
    return provider, model


def build_usage_record(
    *,
    project_id: uuid.UUID,
    conversation_id: uuid.UUID,
    message_id: int,
    model_calls: int,
    input_tokens: int,
    output_tokens: int,
    tool_calls: int,
    latency_ms: int,
    guard: str,
) -> UsageRecord:
    provider, model = current_model_name()
    return UsageRecord(
        project_id=project_id,
        conversation_id=conversation_id,
        message_id=message_id,
        provider=provider[:20],
        model=model[:100],
        model_calls=max(model_calls, 0),
        input_tokens=max(input_tokens, 0),
        output_tokens=max(output_tokens, 0),
        tool_calls=max(tool_calls, 0),
        latency_ms=max(latency_ms, 0),
        guard=guard if guard in USAGE_GUARD_STATES else "off",
        estimated_cost_micros=estimate_cost_micros(
            max(input_tokens, 0),
            max(output_tokens, 0),
            settings.ai_input_price_per_million_tokens,
            settings.ai_output_price_per_million_tokens,
        ),
    )


@dataclass(frozen=True)
class UsageSummary:
    replies: int
    model_calls: int
    input_tokens: int
    output_tokens: int
    tool_calls: int
    average_latency_ms: int
    estimated_cost_micros: int | None  # None when no reply in the period has an estimate
    guard_counts: dict[str, int]


def usage_summary(db: Session, *, project_id: uuid.UUID, since: datetime | None = None) -> UsageSummary:
    """Totals for ONE project (every query filters by it), optionally only records created at or after `since`."""
    conditions = [UsageRecord.project_id == project_id]
    if since is not None:
        conditions.append(UsageRecord.created_at >= since)
    totals = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(UsageRecord.model_calls), 0),
            func.coalesce(func.sum(UsageRecord.input_tokens), 0),
            func.coalesce(func.sum(UsageRecord.output_tokens), 0),
            func.coalesce(func.sum(UsageRecord.tool_calls), 0),
            func.coalesce(func.avg(UsageRecord.latency_ms), 0),
            func.sum(UsageRecord.estimated_cost_micros),  # NULL when nothing was estimated
        ).where(*conditions)
    ).one()
    guards = db.execute(
        select(UsageRecord.guard, func.count()).where(*conditions).group_by(UsageRecord.guard)
    ).all()
    replies, model_calls, input_tokens, output_tokens, tool_calls, average_latency, cost = totals
    return UsageSummary(
        replies=int(replies),
        model_calls=int(model_calls),
        input_tokens=int(input_tokens),
        output_tokens=int(output_tokens),
        tool_calls=int(tool_calls),
        average_latency_ms=int(round(float(average_latency))),
        estimated_cost_micros=int(cost) if cost is not None else None,
        guard_counts={guard: int(count) for guard, count in guards},
    )
