"""add visitor_sessions and conversations.session_id (plan task 6.13, decision D-073)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-07

Changes (see docs/PHASE6_DESIGN.md, section 2):
  * New `visitor_sessions`: one row per anonymous widget visitor, with the project it belongs to, the website that
    created it, and when it was last used and expires. Unique on (id, project_id) so other tables can point at both.
  * `conversations` gets a NULLABLE `session_id`, tied to the session of the SAME project by a composite foreign key
    (session_id, project_id), so the database refuses a conversation attached to another project's session.
    Existing conversations keep an empty session_id: no session can reach them (they are development leftovers).

No existing data is changed or deleted.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '0008'
down_revision: Union[str, Sequence[str], None] = '0007'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('visitor_sessions',
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('origin', sa.String(length=300), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint('expires_at > created_at', name='ck_visitor_sessions_expiry'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'project_id', name='uq_visitor_sessions_id_project')
    )
    op.create_index('ix_visitor_sessions_project', 'visitor_sessions', ['project_id'], unique=False)

    op.add_column('conversations', sa.Column('session_id', sa.Uuid(), nullable=True))
    op.create_foreign_key(
        'fk_conversations_session_project', 'conversations', 'visitor_sessions',
        ['session_id', 'project_id'], ['id', 'project_id'],
    )
    op.create_index('ix_conversations_session', 'conversations', ['session_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_conversations_session', table_name='conversations')
    op.drop_constraint('fk_conversations_session_project', 'conversations', type_='foreignkey')
    op.drop_column('conversations', 'session_id')
    op.drop_index('ix_visitor_sessions_project', table_name='visitor_sessions')
    op.drop_table('visitor_sessions')
