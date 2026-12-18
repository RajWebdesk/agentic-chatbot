"""remember which store cart belongs to which visitor session (plan task 9.8; decision D-085)

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-11

New table `visitor_carts`: at most one row per visitor session, holding the store's own cart id. The cart id is a bearer
secret on some platforms (anyone holding it can read and change the cart), so it is kept only here, on the server, and is
never given to the AI or the browser. The row is tied to the session of the SAME project by a composite foreign key, like
conversations, and disappears with its session. Nothing else holds cart contents: the store is the single source of truth.

No existing data is changed or deleted.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '0012'
down_revision: Union[str, Sequence[str], None] = '0011'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('visitor_carts',
    sa.Column('session_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('cart_id', sa.String(length=500), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['session_id', 'project_id'], ['visitor_sessions.id', 'visitor_sessions.project_id'],
                            name='fk_visitor_carts_session_project', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('session_id')
    )
    op.create_index('ix_visitor_carts_project', 'visitor_carts', ['project_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_visitor_carts_project', table_name='visitor_carts')
    op.drop_table('visitor_carts')
