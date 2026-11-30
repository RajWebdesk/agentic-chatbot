"""create connection_test table and enable pgvector

Revision ID: 0001
Revises: 
Create Date: 2026-11-30 23:57:51.686955

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0001'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Added by hand: Alembic cannot detect extensions. pgvector is needed for the
    # knowledge base (Phase 5); enabling it now means every fresh database has it.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table('connection_test',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('message', sa.String(length=200), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('connection_test')
    # The vector extension is intentionally left installed on downgrade.
