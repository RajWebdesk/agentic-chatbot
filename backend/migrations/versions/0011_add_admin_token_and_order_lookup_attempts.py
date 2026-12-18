"""add the order-reading credential and order_lookup_attempts (plan tasks 9.6, 9.7, 9.11; decision D-085)

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-11

Changes (see docs/PHASE9_DESIGN.md, sections 4 and 7):
  * `store_connections` gets three NULLABLE columns for a SECOND credential: the Shopify Admin API token that is allowed to
    read orders. It is stored encrypted like the first token (sealed together with its project and shop, under a different
    label so one token can never be opened as the other). A connection without it simply cannot look up orders. A check
    keeps the token and its key version together.
  * New `order_lookup_attempts`: one row per attempt to prove ownership of an order, with the project, the visitor session,
    whether it worked, and a one-way hash of the order number (never the number, never the email or phone the customer typed).
    The backend counts recent rows to slow down guessing (per session and per project). Tied to the session of the SAME
    project by a composite foreign key, like conversations.

No existing data is changed or deleted.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '0011'
down_revision: Union[str, Sequence[str], None] = '0010'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('store_connections', sa.Column('admin_encrypted_token', sa.Text(), nullable=True))
    op.add_column('store_connections', sa.Column('admin_key_version', sa.Integer(), nullable=True))
    op.add_column('store_connections', sa.Column('admin_updated_at', sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        'ck_store_connections_admin_token_pair', 'store_connections',
        '(admin_encrypted_token IS NULL) = (admin_key_version IS NULL)',
    )

    op.create_table('order_lookup_attempts',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('session_id', sa.Uuid(), nullable=False),
    sa.Column('order_hash', sa.String(length=64), nullable=False),
    sa.Column('ok', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['session_id', 'project_id'], ['visitor_sessions.id', 'visitor_sessions.project_id'],
                            name='fk_order_lookup_attempts_session_project', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_order_lookup_attempts_session_time', 'order_lookup_attempts', ['project_id', 'session_id', 'created_at'], unique=False)
    op.create_index('ix_order_lookup_attempts_project_time', 'order_lookup_attempts', ['project_id', 'created_at'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_order_lookup_attempts_project_time', table_name='order_lookup_attempts')
    op.drop_index('ix_order_lookup_attempts_session_time', table_name='order_lookup_attempts')
    op.drop_table('order_lookup_attempts')
    op.drop_constraint('ck_store_connections_admin_token_pair', 'store_connections', type_='check')
    op.drop_column('store_connections', 'admin_updated_at')
    op.drop_column('store_connections', 'admin_key_version')
    op.drop_column('store_connections', 'admin_encrypted_token')
