"""add users (plan task 7.1, decision D-082)

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-11

Changes (see docs/PHASE7_DESIGN.md, section 2):
  * New `users`: one row per dashboard user, mapping the Clerk user id to OUR own id (the id `project_members.user_id`
    uses), plus the email Clerk reports and the last login time. No passwords are stored here.

No existing data is changed or deleted.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '0009'
down_revision: Union[str, Sequence[str], None] = '0008'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('users',
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('clerk_user_id', sa.String(length=100), nullable=False),
    sa.Column('email', sa.String(length=320), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('last_login_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('clerk_user_id')
    )
    op.create_index('ix_users_email_lower', 'users', [sa.text('lower(email)')], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_users_email_lower', table_name='users')
    op.drop_table('users')
