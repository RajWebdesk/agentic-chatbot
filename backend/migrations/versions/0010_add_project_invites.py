"""add project_invites (plan task 7.10, decision D-082)

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-11

Changes (see docs/PHASE7_DESIGN.md, section 3):
  * New `project_invites`: an owner or admin invites a person by email with a role. At most one open invite per email per
    project. The invite is deleted when it is accepted (the person signs in with that verified email) or cancelled, and
    stops working after `expires_at`.

No existing data is changed or deleted.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '0010'
down_revision: Union[str, Sequence[str], None] = '0009'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('project_invites',
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('email', sa.String(length=320), nullable=False),
    sa.Column('role', sa.String(length=20), nullable=False),
    sa.Column('invited_by', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("role IN ('owner', 'admin', 'staff')", name='ck_project_invites_role'),
    sa.CheckConstraint('expires_at > created_at', name='ck_project_invites_expiry'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('uq_project_invites_project_email', 'project_invites', ['project_id', sa.text('lower(email)')], unique=True)
    op.create_index('ix_project_invites_email', 'project_invites', [sa.text('lower(email)')], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_project_invites_email', table_name='project_invites')
    op.drop_index('uq_project_invites_project_email', table_name='project_invites')
    op.drop_table('project_invites')
