"""AI spend ceilings: a function that adds up ALL projects' AI use, and nothing else (Phase 10, step 4; D-088)

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-18

The total daily ceiling must count every project's AI use, but the application's database role sees one project at a time
(Row-Level Security, D-086). So this adds ONE function, `app_ai_usage_since(since)`, that runs with the table owner's rights
(SECURITY DEFINER, with a fixed search_path so nothing can be swapped in) and returns only two totals: tokens and estimated cost
in millionths of a dollar since the given time. It reads no text and returns no row, id or project. Only the application role may
run it. No table changes; the downgrade drops the function.
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0019'
down_revision: Union[str, Sequence[str], None] = '0018'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ROLE = "chatbot_app"


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(
        """
        CREATE FUNCTION app_ai_usage_since(since timestamptz)
        RETURNS TABLE (tokens bigint, cost_micros bigint)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
        AS $$
            SELECT coalesce(sum(input_tokens + output_tokens), 0)::bigint,
                   coalesce(sum(estimated_cost_micros), 0)::bigint
            FROM public.usage_records WHERE created_at >= since
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION app_ai_usage_since(timestamptz) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION app_ai_usage_since(timestamptz) TO {ROLE}")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP FUNCTION app_ai_usage_since(timestamptz)")
