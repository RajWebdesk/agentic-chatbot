"""add project widget id and status, project_settings, project_origins and project_members (plan tasks 6.1 to 6.4, 6.9)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-07

Changes (see docs/PHASE6_DESIGN.md, section 2):
  * `projects` gets `public_widget_id` (unique, random), `status` (active or suspended) and `updated_at`.
    Every existing project (today: the Default project) gets a random widget id.
  * New `project_settings`: one row per project (business details, chatbot name and greeting, project
    instructions, per-project model and knowledge settings). Existing projects get an empty row, which
    means "use the platform defaults".
  * New `project_origins`: websites allowed to use a project's widget. `origin` is unique across ALL projects.
  * New `project_members`: who may manage a project and in which role. No foreign key on `user_id` yet
    (users arrive with login in Phase 7).

No existing data is deleted or rewritten; existing tables other than `projects` are not touched.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '0007'
down_revision: Union[str, Sequence[str], None] = '0006'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # --- projects: widget id, status, updated_at ---
    op.add_column('projects', sa.Column('public_widget_id', sa.String(length=64), nullable=True))
    op.add_column('projects', sa.Column('status', sa.String(length=20), server_default='active', nullable=False))
    op.add_column('projects', sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False))
    # Existing projects get a random id: 'wid_' plus 32 random hex characters (128 bits).
    op.execute("UPDATE projects SET public_widget_id = 'wid_' || replace(gen_random_uuid()::text, '-', '') WHERE public_widget_id IS NULL")
    op.alter_column('projects', 'public_widget_id', nullable=False)
    op.create_unique_constraint('uq_projects_public_widget_id', 'projects', ['public_widget_id'])
    op.create_check_constraint('ck_projects_status', 'projects', "status IN ('active', 'suspended')")

    # --- project_settings ---
    op.create_table('project_settings',
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('business_name', sa.String(length=200), nullable=True),
    sa.Column('support_email', sa.String(length=254), nullable=True),
    sa.Column('chatbot_name', sa.String(length=80), nullable=True),
    sa.Column('greeting', sa.String(length=500), nullable=True),
    sa.Column('project_instructions', sa.Text(), nullable=True),
    sa.Column('ai_temperature', sa.Float(), nullable=True),
    sa.Column('ai_top_p', sa.Float(), nullable=True),
    sa.Column('knowledge_similarity_cutoff', sa.Float(), nullable=True),
    sa.Column('knowledge_top_k', sa.Integer(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('ai_temperature IS NULL OR (ai_temperature >= 0 AND ai_temperature <= 2)', name='ck_project_settings_temperature'),
    sa.CheckConstraint('ai_top_p IS NULL OR (ai_top_p > 0 AND ai_top_p <= 1)', name='ck_project_settings_top_p'),
    sa.CheckConstraint('knowledge_similarity_cutoff IS NULL OR (knowledge_similarity_cutoff >= 0 AND knowledge_similarity_cutoff <= 1)', name='ck_project_settings_cutoff'),
    sa.CheckConstraint('knowledge_top_k IS NULL OR (knowledge_top_k >= 1 AND knowledge_top_k <= 20)', name='ck_project_settings_top_k'),
    sa.CheckConstraint('project_instructions IS NULL OR char_length(project_instructions) <= 2000', name='ck_project_settings_instructions'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('project_id')
    )
    op.execute("INSERT INTO project_settings (project_id) SELECT id FROM projects")

    # --- project_origins ---
    op.create_table('project_origins',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('origin', sa.String(length=300), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint(r"origin ~ '^https?://[^/\s]+$'", name='ck_project_origins_form'),
    sa.CheckConstraint('origin = lower(origin)', name='ck_project_origins_lowercase'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('origin', name='uq_project_origins_origin')
    )
    op.create_index('ix_project_origins_project', 'project_origins', ['project_id'], unique=False)

    # --- project_members ---
    op.create_table('project_members',
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('role', sa.String(length=20), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("role IN ('owner', 'admin', 'staff')", name='ck_project_members_role'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('project_id', 'user_id')
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('project_members')
    op.drop_index('ix_project_origins_project', table_name='project_origins')
    op.drop_table('project_origins')
    op.drop_table('project_settings')
    op.drop_constraint('ck_projects_status', 'projects', type_='check')
    op.drop_constraint('uq_projects_public_widget_id', 'projects', type_='unique')
    op.drop_column('projects', 'updated_at')
    op.drop_column('projects', 'status')
    op.drop_column('projects', 'public_widget_id')
