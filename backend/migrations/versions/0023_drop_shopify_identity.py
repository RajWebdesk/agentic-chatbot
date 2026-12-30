"""Remove the tables of the signed-in Shopify customers feature (D-107)

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-30

The feature was removed. Drops `shopify_identity` (saved app secrets) and `session_customers` (which signed-in customer a
visitor was): what they held is gone for good. No other table is touched. 0022 stays in the history because databases that
already ran it need it to be found. The downgrade recreates the two tables, empty.
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0023'
down_revision: Union[str, Sequence[str], None] = '0022'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ROLE = "chatbot_app"


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("DROP TABLE session_customers")
    op.execute("DROP TABLE shopify_identity")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(
        """
        CREATE TABLE shopify_identity (
            project_id uuid PRIMARY KEY REFERENCES projects (id) ON DELETE CASCADE,
            encrypted_secret text NOT NULL,
            key_version integer NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            last_seen_at timestamptz,
            CONSTRAINT ck_shopify_identity_key_version CHECK (key_version >= 1)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE session_customers (
            session_id uuid PRIMARY KEY,
            project_id uuid NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            customer_id varchar(20) NOT NULL,
            name varchar(200),
            email varchar(320),
            linked_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_session_customers_session_project FOREIGN KEY (session_id, project_id)
                REFERENCES visitor_sessions (id, project_id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX ix_session_customers_project ON session_customers (project_id)")
    for table in ("shopify_identity", "session_customers"):
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {ROLE}")
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY project_isolation ON {table} FOR ALL TO {ROLE} "
            "USING (project_id = app_project_id()) WITH CHECK (project_id = app_project_id())"
        )
