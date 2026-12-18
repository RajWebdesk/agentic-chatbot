"""Row-Level Security and the limited application role (plan tasks 10.3 and 10.10; decisions D-081, D-074)

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-18

What this does (docs/PHASE10_DESIGN.md section 4.2):
  * Creates the database role `chatbot_app`: no superuser, no bypass of row policies, no creating roles or databases, and NO LOGIN
    (a migration must not hold a password). In production an operator gives it a login and a password by hand
    (`ALTER ROLE chatbot_app WITH LOGIN PASSWORD '...'`, see the runbook) and the application connects AS it. In development the
    application logs in as the owner and switches to it with `DATABASE_SET_ROLE=chatbot_app`.
  * Gives that role the rights it needs on the application tables (read, insert, update, delete; NOT on `alembic_version`) and
    on the sequences. It cannot change the schema.
  * Turns Row-Level Security ON for every table that holds project data and adds the policies below. The OWNER role (used by
    migrations and operator scripts) is not subject to them, by design: it is the key to the building, not a tenant.
  * Four small helper functions read the per-transaction settings the application sets (`app/rls.py`): `app.project_id`,
    `app.user_id`, `app.user_email`, `app.widget_id`. A setting that is missing or empty means NO ROW MATCHES (fail closed).

Policies:
  * Tables with a `project_id` column (15 of them): the row is visible and writable only when `project_id = app_project_id()`.
  * `projects`: readable when it is THE project of the request, or the one a widget id names (opening a visitor session), or one
    the signed-in user is a member of (the dashboard's project list). Written only when it is the request's own project.
  * `project_members`: readable for the request's project and for the user's own memberships; written only in the request's project.
  * `project_invites`: readable for the request's project and for invitations addressed to the user's VERIFIED email (accepting
    on sign-in); written only in the request's project (the "lock for update" read also sees the user's invitations).
  * `users` and `connection_test` hold no project data and have no policy.

No existing data is changed or deleted. The downgrade removes the policies, switches RLS off, and drops the role and functions.
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0017'
down_revision: Union[str, Sequence[str], None] = '0016'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ROLE = "chatbot_app"

# Every table with a plain `project_id` column.
PROJECT_TABLES = (
    "project_settings", "project_origins", "visitor_sessions", "conversations", "messages", "tool_calls", "store_connections",
    "order_lookup_attempts", "visitor_carts", "verified_orders", "pending_actions", "support_requests", "knowledge_documents",
    "knowledge_chunks", "usage_records",
)
# Tables with their own policies (above).
SPECIAL_TABLES = ("projects", "project_members", "project_invites")
# Tables with no project data: the role may use them, there is no policy.
OPEN_TABLES = ("users", "connection_test")


def upgrade() -> None:
    """Upgrade schema."""
    # --- the settings readers (STABLE, so the planner can evaluate them once per statement)
    op.execute("CREATE FUNCTION app_project_id() RETURNS uuid LANGUAGE sql STABLE AS $$ SELECT nullif(current_setting('app.project_id', true), '')::uuid $$")
    op.execute("CREATE FUNCTION app_user_id() RETURNS uuid LANGUAGE sql STABLE AS $$ SELECT nullif(current_setting('app.user_id', true), '')::uuid $$")
    op.execute("CREATE FUNCTION app_user_email() RETURNS text LANGUAGE sql STABLE AS $$ SELECT nullif(current_setting('app.user_email', true), '') $$")
    op.execute("CREATE FUNCTION app_widget_id() RETURNS text LANGUAGE sql STABLE AS $$ SELECT nullif(current_setting('app.widget_id', true), '') $$")

    # --- the limited role (no password here: an operator adds a login by hand in production)
    op.execute(f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN
                CREATE ROLE {ROLE} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
            END IF;
        END
        $$
    """)
    op.execute(f"GRANT {ROLE} TO CURRENT_USER")  # lets a non-superuser owner switch to it (a no-op need for a superuser)
    op.execute(f"GRANT USAGE ON SCHEMA public TO {ROLE}")
    for table in (*PROJECT_TABLES, *SPECIAL_TABLES, *OPEN_TABLES):
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {ROLE}")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {ROLE}")

    # --- tables that belong to one project
    for table in PROJECT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY project_isolation ON {table} FOR ALL TO {ROLE} "
            f"USING (project_id = app_project_id()) WITH CHECK (project_id = app_project_id())"
        )

    # --- projects
    op.execute("ALTER TABLE projects ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY projects_read ON projects FOR SELECT TO {ROLE} USING ("
        "id = app_project_id() OR public_widget_id = app_widget_id() "
        "OR id IN (SELECT project_id FROM project_members WHERE user_id = app_user_id()))"
    )
    op.execute(f"CREATE POLICY projects_insert ON projects FOR INSERT TO {ROLE} WITH CHECK (id = app_project_id())")
    op.execute(f"CREATE POLICY projects_update ON projects FOR UPDATE TO {ROLE} USING (id = app_project_id()) WITH CHECK (id = app_project_id())")
    op.execute(f"CREATE POLICY projects_delete ON projects FOR DELETE TO {ROLE} USING (id = app_project_id())")

    # --- memberships
    op.execute("ALTER TABLE project_members ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY members_read ON project_members FOR SELECT TO {ROLE} USING (project_id = app_project_id() OR user_id = app_user_id())")
    op.execute(f"CREATE POLICY members_insert ON project_members FOR INSERT TO {ROLE} WITH CHECK (project_id = app_project_id())")
    op.execute(f"CREATE POLICY members_update ON project_members FOR UPDATE TO {ROLE} USING (project_id = app_project_id()) WITH CHECK (project_id = app_project_id())")
    op.execute(f"CREATE POLICY members_delete ON project_members FOR DELETE TO {ROLE} USING (project_id = app_project_id())")

    # --- invitations
    op.execute("ALTER TABLE project_invites ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY invites_read ON project_invites FOR SELECT TO {ROLE} USING (project_id = app_project_id() OR lower(email) = app_user_email())")
    op.execute(f"CREATE POLICY invites_insert ON project_invites FOR INSERT TO {ROLE} WITH CHECK (project_id = app_project_id())")
    op.execute(
        f"CREATE POLICY invites_update ON project_invites FOR UPDATE TO {ROLE} "
        "USING (project_id = app_project_id() OR lower(email) = app_user_email()) WITH CHECK (project_id = app_project_id())"
    )
    op.execute(f"CREATE POLICY invites_delete ON project_invites FOR DELETE TO {ROLE} USING (project_id = app_project_id())")


def downgrade() -> None:
    """Downgrade schema."""
    for table in (*PROJECT_TABLES,):
        op.execute(f"DROP POLICY project_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    for table, names in {
        "projects": ("projects_read", "projects_insert", "projects_update", "projects_delete"),
        "project_members": ("members_read", "members_insert", "members_update", "members_delete"),
        "project_invites": ("invites_read", "invites_insert", "invites_update", "invites_delete"),
    }.items():
        for name in names:
            op.execute(f"DROP POLICY {name} ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute(f"DROP OWNED BY {ROLE}")  # takes back every grant
    op.execute(f"DROP ROLE {ROLE}")
    for function in ("app_widget_id", "app_user_email", "app_user_id", "app_project_id"):
        op.execute(f"DROP FUNCTION {function}()")
