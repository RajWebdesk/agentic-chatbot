"""Per-address limits: a keyed hash of the visitor's network address on each session (Phase 10, step 3)

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-18

Adds ONE nullable column, `visitor_sessions.client_hash` (a keyed one-way label, never the address itself, see
app/client_address.py), and an index for counting sessions per project and address. Existing sessions keep NULL and are simply
not counted per address. No data is changed or deleted. The new column needs no policy: the table already has its project policy
and the application role's table-level grant covers new columns.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0018'
down_revision: Union[str, Sequence[str], None] = '0017'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("visitor_sessions", sa.Column("client_hash", sa.String(length=64), nullable=True))
    op.create_index("ix_visitor_sessions_client", "visitor_sessions", ["project_id", "client_hash", "created_at"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_visitor_sessions_client", table_name="visitor_sessions")
    op.drop_column("visitor_sessions", "client_hash")
