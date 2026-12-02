"""add knowledge_documents and knowledge_chunks (Phase 5)

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-03

Two new tables for the knowledge base: the files a business uploads, and the searchable pieces
of text cut from them (with their embeddings). Nothing existing is changed. The `vector`
extension was enabled by migration 0001.

Project isolation is enforced by the database: a chunk points at (document_id, project_id)
together, so it can never belong to a different project than its document.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.db_types import Vector

# revision identifiers, used by Alembic.
revision: str = '0005'
down_revision: Union[str, Sequence[str], None] = '0004'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

EMBEDDING_DIMENSIONS = 768  # frozen here on purpose: a migration must not change when the app does


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('knowledge_documents',
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('filename', sa.String(length=120), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('kind', sa.String(length=10), nullable=False),
    sa.Column('size_bytes', sa.Integer(), nullable=False),
    sa.Column('content_sha256', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=20), server_default='processing', nullable=False),
    sa.Column('error_code', sa.String(length=40), nullable=True),
    sa.Column('error_message', sa.String(length=300), nullable=True),
    sa.Column('chunk_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('embedding_model', sa.String(length=100), nullable=True),
    sa.Column('storage_key', sa.String(length=300), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("kind IN ('txt', 'pdf', 'docx')", name='ck_knowledge_documents_kind'),
    sa.CheckConstraint("status IN ('processing', 'ready', 'failed')", name='ck_knowledge_documents_status'),
    sa.CheckConstraint('size_bytes >= 0', name='ck_knowledge_documents_size'),
    sa.CheckConstraint('chunk_count >= 0', name='ck_knowledge_documents_chunk_count'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'project_id', name='uq_knowledge_documents_id_project'),
    sa.UniqueConstraint('project_id', 'content_sha256', name='uq_knowledge_documents_project_content')
    )
    op.create_index('ix_knowledge_documents_project_created', 'knowledge_documents', ['project_id', 'created_at'], unique=False)

    op.create_table('knowledge_chunks',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('document_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('chunk_index', sa.Integer(), nullable=False),
    sa.Column('heading', sa.String(length=200), nullable=True),
    sa.Column('content', sa.Text(), nullable=False),
    sa.Column('embedding', Vector(EMBEDDING_DIMENSIONS), nullable=False),
    sa.Column('embedding_model', sa.String(length=100), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('chunk_index >= 0', name='ck_knowledge_chunks_index'),
    sa.ForeignKeyConstraint(['document_id', 'project_id'], ['knowledge_documents.id', 'knowledge_documents.project_id'], name='fk_knowledge_chunks_document_project', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('document_id', 'chunk_index', name='uq_knowledge_chunks_document_index')
    )
    op.create_index('ix_knowledge_chunks_project_document', 'knowledge_chunks', ['project_id', 'document_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_knowledge_chunks_project_document', table_name='knowledge_chunks')
    op.drop_table('knowledge_chunks')
    op.drop_index('ix_knowledge_documents_project_created', table_name='knowledge_documents')
    op.drop_table('knowledge_documents')
