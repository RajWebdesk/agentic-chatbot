"""Recognising a shopper signed in to a Shopify store (app/shopify_identity.py)

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-30

Two new tables: `shopify_identity` (one Shopify app's client secret per project, encrypted) and `session_customers` (which
signed-in customer a visitor session belongs to). Nothing existing is changed and no row is touched, so the code can be deployed
before this runs. Turn SHOPIFY_IDENTITY_ENABLED on only after it has. The downgrade drops both tables.
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0022'
down_revision: Union[str, Sequence[str], None] = '0021'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ROLE = "chatbot_app"
TABLES = ("shopify_identity", "session_customers")


def upgrade() -> None:
    """Upgrade schema."""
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
    for table in TABLES:
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {ROLE}")
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY project_isolation ON {table} FOR ALL TO {ROLE} "
            "USING (project_id = app_project_id()) WITH CHECK (project_id = app_project_id())"
        )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP TABLE session_customers")
    op.execute("DROP TABLE shopify_identity")
