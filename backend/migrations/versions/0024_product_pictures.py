"""What the AI saw in each product picture, so customers can search by how products look (app/pictures/)

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-31

One new table, `product_pictures` (no customer data: the store's own public pictures), and one function that lets the
background scan learn WHICH projects have a connected store, and nothing else about them. Nothing existing is changed and
no row is touched. Turn PICTURE_SEARCH_ENABLED on only after this has run.
The downgrade drops both: the pictures are simply read again if the feature comes back.
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0024'
down_revision: Union[str, Sequence[str], None] = '0023'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ROLE = "chatbot_app"


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(
        """
        CREATE TABLE product_pictures (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            project_id uuid NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            product_id varchar(100) NOT NULL,
            image_url varchar(1000) NOT NULL,
            design varchar(200),
            description varchar(2000) NOT NULL,
            main_colours text[] NOT NULL DEFAULT '{}',
            accent_colours text[] NOT NULL DEFAULT '{}',
            embedding vector(768),
            embedding_model varchar(100),
            scanned_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_product_pictures UNIQUE (project_id, product_id, image_url)
        )
        """
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON product_pictures TO {ROLE}")
    op.execute("ALTER TABLE product_pictures ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY project_isolation ON product_pictures FOR ALL TO {ROLE} "
        "USING (project_id = app_project_id()) WITH CHECK (project_id = app_project_id())"
    )
    # Runs as its owner, so the scan (which has no project yet) can learn the ids of the projects to visit. Ids only.
    op.execute(
        "CREATE FUNCTION app_projects_with_store() RETURNS SETOF uuid "
        "LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp "
        "AS $$ SELECT project_id FROM store_connections WHERE status = 'active' $$"
    )
    op.execute("REVOKE ALL ON FUNCTION app_projects_with_store() FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION app_projects_with_store() TO {ROLE}")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP FUNCTION app_projects_with_store()")
    op.execute("DROP TABLE product_pictures")
