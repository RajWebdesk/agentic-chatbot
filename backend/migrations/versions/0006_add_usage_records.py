"""add usage_records (plan task 3.15)

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-03

One new table: what each assistant reply used (AI calls, tokens, tools, time, response-check outcome and,
when prices are configured, an estimated cost). Nothing existing is changed.

A usage record hangs off the assistant reply with a composite foreign key (message, conversation, project),
the same pattern as `tool_calls`, so the database refuses to file it under another project than its message.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '0006'
down_revision: Union[str, Sequence[str], None] = '0005'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('usage_records',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('conversation_id', sa.Uuid(), nullable=False),
    sa.Column('message_id', sa.BigInteger(), nullable=False),
    sa.Column('provider', sa.String(length=20), nullable=False),
    sa.Column('model', sa.String(length=100), nullable=False),
    sa.Column('model_calls', sa.Integer(), nullable=False),
    sa.Column('input_tokens', sa.Integer(), nullable=False),
    sa.Column('output_tokens', sa.Integer(), nullable=False),
    sa.Column('tool_calls', sa.Integer(), nullable=False),
    sa.Column('latency_ms', sa.Integer(), nullable=False),
    sa.Column('guard', sa.String(length=10), nullable=False),
    sa.Column('estimated_cost_micros', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('model_calls >= 0 AND input_tokens >= 0 AND output_tokens >= 0 AND tool_calls >= 0 AND latency_ms >= 0', name='ck_usage_records_counts'),
    sa.CheckConstraint("guard IN ('off', 'ok', 'corrected', 'replaced', 'logged')", name='ck_usage_records_guard'),
    sa.CheckConstraint('estimated_cost_micros IS NULL OR estimated_cost_micros >= 0', name='ck_usage_records_cost'),
    sa.ForeignKeyConstraint(['message_id', 'conversation_id', 'project_id'], ['messages.id', 'messages.conversation_id', 'messages.project_id'], name='fk_usage_records_message_conversation_project', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('message_id', name='uq_usage_records_message')
    )
    op.create_index('ix_usage_records_project_created', 'usage_records', ['project_id', 'created_at'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_usage_records_project_created', table_name='usage_records')
    op.drop_table('usage_records')
