"""verified orders and pending actions (plan tasks 9.9, 9.11 to 9.16; decision D-085)

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-11

Changes (docs/PHASE9_DESIGN.md sections 6 and 7):
  * `verified_orders`: "this visitor session proved it owns order X" (the proof itself, order number plus email or phone, is
    checked once by the backend and never stored). Later steps (return eligibility, requests) rely on this record instead of
    asking for the contact again. One row per session and order; tied to the session of the SAME project.
  * `pending_actions`: one row per sensitive action the assistant proposes. The assistant can only PROPOSE; the customer's
    Confirm button (a separate endpoint) is the only thing that moves a row on. It keeps the exact parameters and a hash of
    them with the order facts they were based on, the status, a dated history (the audit trail) and the result. Tied to the
    session of the same project and, once the reply is saved, to the conversation of the same project.

No existing data is changed or deleted.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '0013'
down_revision: Union[str, Sequence[str], None] = '0012'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('verified_orders',
    sa.Column('session_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('order_number', sa.String(length=40), nullable=False),
    sa.Column('verified_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['session_id', 'project_id'], ['visitor_sessions.id', 'visitor_sessions.project_id'],
                            name='fk_verified_orders_session_project', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('session_id', 'order_number')
    )
    op.create_index('ix_verified_orders_project', 'verified_orders', ['project_id'], unique=False)

    op.create_table('pending_actions',
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('session_id', sa.Uuid(), nullable=False),
    sa.Column('conversation_id', sa.Uuid(), nullable=True),
    sa.Column('kind', sa.String(length=40), nullable=False),
    sa.Column('order_number', sa.String(length=40), nullable=False),
    sa.Column('parameters', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('params_hash', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=20), server_default='pending', nullable=False),
    sa.Column('history', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('result', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("status IN ('pending', 'executing', 'executed', 'failed', 'refused', 'cancelled', 'expired')",
                       name='ck_pending_actions_status'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['session_id', 'project_id'], ['visitor_sessions.id', 'visitor_sessions.project_id'],
                            name='fk_pending_actions_session_project', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['conversation_id', 'project_id'], ['conversations.id', 'conversations.project_id'],
                            name='fk_pending_actions_conversation_project', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_pending_actions_project_status', 'pending_actions', ['project_id', 'status', 'created_at'], unique=False)
    op.create_index('ix_pending_actions_session', 'pending_actions', ['session_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_pending_actions_session', table_name='pending_actions')
    op.drop_index('ix_pending_actions_project_status', table_name='pending_actions')
    op.drop_table('pending_actions')
    op.drop_index('ix_verified_orders_project', table_name='verified_orders')
    op.drop_table('verified_orders')
