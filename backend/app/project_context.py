"""The project context: everything the backend knows about the project of ONE customer request (Phase 6, tasks 6.6, 6.12).

It is built here, from the database, for the project that the trusted resolver found (`app/sessions.py`). The customer,
the request body and the AI never supply any of it, and the AI never sees it as data: only the parts that belong in the
prompt are placed there by `app/agent/prompts.py`, and only the knowledge settings reach the tools, through
`ToolContext`. A setting that is empty means "use the platform default" (the value from `.env`).
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Project, ProjectOrigin, ProjectSettings, StoreConnection, VisitorSession
from app.sessions import SESSION_ENDED, ResolvedSession


@dataclass(frozen=True)
class ProjectContext:
    project_id: uuid.UUID
    session_id: uuid.UUID
    project_name: str
    # What the assistant calls the business: the saved business name, else the project name.
    business_name: str
    assistant_name: str | None
    greeting: str | None
    support_email: str | None
    project_instructions: str | None
    ai_temperature: float | None
    ai_top_p: float | None
    knowledge_similarity_cutoff: float | None
    knowledge_top_k: int | None
    # The platform of this project's ACTIVE store connection ("shopify"), or None when it has none (task 6.12).
    platform: str | None
    # The merchant's opt-in switches (Phase 9): whether the order and cart tools may be offered to the AI at all.
    enable_order_tools: bool = False
    enable_cart_tools: bool = False
    # The allowed website this visitor is chatting on, so the assistant can give its address (D-098).
    website: str | None = None


def _website(db: Session, resolved: ResolvedSession) -> str | None:
    """The session's website if it is still allowed, else the first allowed public one. Always an address the owner saved."""
    allowed = db.scalars(
        select(ProjectOrigin.origin).where(ProjectOrigin.project_id == resolved.project_id).order_by(ProjectOrigin.id)
    ).all()
    session = db.get(VisitorSession, resolved.session_id)
    if session is not None and session.origin in allowed:
        return session.origin
    return next((origin for origin in allowed if origin.startswith("https://")), None)


def load_project_context(db: Session, resolved: ResolvedSession) -> ProjectContext:
    """Build the context for the resolved project. Raises SESSION_ENDED if the project no longer exists."""
    project = db.get(Project, resolved.project_id)
    if project is None:
        raise SESSION_ENDED
    settings_row = db.get(ProjectSettings, project.id)
    platform = db.scalar(
        select(StoreConnection.platform).where(
            StoreConnection.project_id == project.id, StoreConnection.status == "active"
        )
    )

    def saved(name: str):
        return getattr(settings_row, name) if settings_row is not None else None

    return ProjectContext(
        project_id=project.id,
        session_id=resolved.session_id,
        project_name=project.name,
        business_name=saved("business_name") or project.name,
        assistant_name=saved("chatbot_name"),
        greeting=saved("greeting"),
        support_email=saved("support_email"),
        project_instructions=saved("project_instructions"),
        ai_temperature=saved("ai_temperature"),
        ai_top_p=saved("ai_top_p"),
        knowledge_similarity_cutoff=saved("knowledge_similarity_cutoff"),
        knowledge_top_k=saved("knowledge_top_k"),
        platform=platform,
        enable_order_tools=bool(saved("enable_order_tools")),
        enable_cart_tools=bool(saved("enable_cart_tools")),
        website=_website(db, resolved),
    )

