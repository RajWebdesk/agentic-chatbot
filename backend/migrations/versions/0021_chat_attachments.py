"""Files customers send in the chat (app/attachments.py)

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-30

One new table, `chat_attachments`: the name, type, size and storage place of a file (the file itself is in the file store).
Nothing existing is changed and no row is touched. Turn ATTACHMENTS_ENABLED on only after this has run.
The downgrade drops the table: the stored files would then stay behind in the file store.
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0021'
down_revision: Union[str, Sequence[str], None] = '0020'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ROLE = "chatbot_app"


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(
        """
        CREATE TABLE chat_attachments (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            project_id uuid NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            session_id uuid NOT NULL,
            conversation_id uuid NOT NULL,
            message_id bigint NOT NULL,
            filename varchar(200) NOT NULL,
            content_type varchar(100) NOT NULL,
            size_bytes integer NOT NULL,
            storage_key varchar(200) NOT NULL,
            stored_in varchar(10) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_chat_attachments_content_type CHECK (content_type IN (
                'image/jpeg', 'image/png', 'image/webp', 'application/pdf',
                'application/vnd.openxmlformats-officedocument.wordprocessingml.document')),
            CONSTRAINT ck_chat_attachments_size CHECK (size_bytes > 0),
            CONSTRAINT ck_chat_attachments_stored_in CHECK (stored_in IN ('local', 's3')),
            CONSTRAINT fk_chat_attachments_session_project FOREIGN KEY (session_id, project_id)
                REFERENCES visitor_sessions (id, project_id) ON DELETE CASCADE,
            CONSTRAINT fk_chat_attachments_message_conversation_project FOREIGN KEY (message_id, conversation_id, project_id)
                REFERENCES messages (id, conversation_id, project_id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX ix_chat_attachments_project_created ON chat_attachments (project_id, created_at)")
    op.execute("CREATE INDEX ix_chat_attachments_conversation ON chat_attachments (conversation_id)")
    op.execute("CREATE INDEX ix_chat_attachments_session ON chat_attachments (session_id, created_at)")
    op.execute("CREATE INDEX ix_chat_attachments_message ON chat_attachments (message_id)")
    op.execute(f"GRANT SELECT, INSERT ON chat_attachments TO {ROLE}")
    op.execute("ALTER TABLE chat_attachments ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY project_isolation ON chat_attachments FOR ALL TO {ROLE} "
        "USING (project_id = app_project_id()) WITH CHECK (project_id = app_project_id())"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP TABLE chat_attachments")
