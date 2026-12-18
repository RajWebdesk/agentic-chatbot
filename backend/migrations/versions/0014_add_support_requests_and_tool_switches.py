"""support requests, request review, and per-project tool switches (plan tasks 9.10, 7.x dashboard views; decision D-085)

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-11

Changes (docs/PHASE9_DESIGN.md sections 5, 7 and 8):
  * `support_requests`: a customer asked for a human. Project, visitor session, the conversation (once the reply is saved),
    the reason the customer gave, a status (open or handled) and who handled it and when. Tied to the session and the
    conversation of the SAME project by composite foreign keys. The dashboard lists them; no email is sent yet.
  * `pending_actions` gets `reviewed_at` and `reviewed_by`: staff mark an executed return request as reviewed. (`reviewed_by`
    has no foreign key to users on purpose, like `project_members.user_id`.)
  * `project_settings` gets two switches, `enable_order_tools` and `enable_cart_tools`, both OFF for every project (existing
    ones included): a merchant opts in to the assistant looking up orders (also needs the order-reading token) and changing
    carts. Until they switch them on, those tools are not offered to the AI at all.

No existing data is changed or deleted.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '0014'
down_revision: Union[str, Sequence[str], None] = '0013'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('support_requests',
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('session_id', sa.Uuid(), nullable=False),
    sa.Column('conversation_id', sa.Uuid(), nullable=True),
    sa.Column('reason', sa.String(length=500), nullable=False),
    sa.Column('status', sa.String(length=20), server_default='open', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('handled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('handled_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("status IN ('open', 'handled')", name='ck_support_requests_status'),
    sa.CheckConstraint("(status = 'handled') = (handled_at IS NOT NULL)", name='ck_support_requests_handled_pair'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['session_id', 'project_id'], ['visitor_sessions.id', 'visitor_sessions.project_id'],
                            name='fk_support_requests_session_project', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['conversation_id', 'project_id'], ['conversations.id', 'conversations.project_id'],
                            name='fk_support_requests_conversation_project', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_support_requests_project_status', 'support_requests', ['project_id', 'status', 'created_at'], unique=False)
    op.create_index('ix_support_requests_session', 'support_requests', ['session_id', 'created_at'], unique=False)

    op.add_column('pending_actions', sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('pending_actions', sa.Column('reviewed_by', sa.Uuid(), nullable=True))

    op.add_column('project_settings', sa.Column('enable_order_tools', sa.Boolean(), server_default=sa.text('false'), nullable=False))
    op.add_column('project_settings', sa.Column('enable_cart_tools', sa.Boolean(), server_default=sa.text('false'), nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('project_settings', 'enable_cart_tools')
    op.drop_column('project_settings', 'enable_order_tools')
    op.drop_column('pending_actions', 'reviewed_by')
    op.drop_column('pending_actions', 'reviewed_at')
    op.drop_index('ix_support_requests_session', table_name='support_requests')
    op.drop_index('ix_support_requests_project_status', table_name='support_requests')
    op.drop_table('support_requests')
