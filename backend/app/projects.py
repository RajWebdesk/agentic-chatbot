"""Project management: create projects, change their settings, and manage the websites allowed to use them.

Phase 6 (tasks 6.2 to 6.4). Nothing here decides which project a customer request belongs to: that is the
trusted resolver (a later Phase 6 step). Functions only change the database session they are given and
do NOT commit: the caller (an endpoint or a script) commits, so one request is one transaction.

Who may call these functions (roles) is checked by the caller, not here (Phase 6, task 6.10).
"""

import uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit

from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import rls
from app.config import settings
from app.limits import lock_until_commit
from app.models import Project, ProjectMember, ProjectOrigin, ProjectSettings, VisitorSession, new_widget_id

# The settings columns a caller may change (project_id and updated_at are never taken from a caller).
SETTINGS_FIELDS = (
    "business_name",
    "support_email",
    "chatbot_name",
    "greeting",
    "project_instructions",
    "ai_temperature",
    "ai_top_p",
    "knowledge_similarity_cutoff",
    "knowledge_top_k",
    "enable_order_tools",
    "enable_cart_tools",
)

PROJECT_STATUSES = ("active", "suspended")


class ProjectError(Exception):
    """A project rule was broken. `code` is stable; `message` is safe to show to the person managing the project."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def normalize_origin(raw: str) -> str:
    """Turn what a person typed into the stored form: `scheme://host[:port]`, lower-case, no path.

    Only http and https websites are allowed. A path, query, fragment, user name or password is refused rather than
    silently dropped, so the stored value is exactly what the browser will send in its `Origin` header.
    """
    text = (raw or "").strip()
    if not text or any(ch.isspace() for ch in text) or "\x00" in text:
        raise ProjectError("invalid_origin", "Enter a website address such as https://shop.example.com")
    try:
        parts = urlsplit(text)
        port = parts.port  # raises ValueError for a bad port
        host = parts.hostname
    except ValueError as exc:
        raise ProjectError("invalid_origin", "That website address is not valid.") from exc
    if parts.scheme.lower() not in ("http", "https") or not host:
        raise ProjectError("invalid_origin", "The address must start with http:// or https://")
    if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username or parts.password:
        raise ProjectError("invalid_origin", "Give only the website (scheme, host and optional port), without a path.")
    host_text = f"[{host}]" if ":" in host else host  # IPv6 literal
    default_port = 443 if parts.scheme.lower() == "https" else 80
    shown_port = "" if port in (None, default_port) else f":{port}"
    return f"{parts.scheme.lower()}://{host_text.lower()}{shown_port}"


def create_project(db: Session, name: str, *, created_by: uuid.UUID | None = None, **settings_values: object) -> Project:
    """A new active project with a fresh widget id and a settings row (empty unless values are given)."""
    unknown = set(settings_values) - set(SETTINGS_FIELDS)
    if unknown:
        raise ProjectError("unknown_setting", f"Unknown setting: {sorted(unknown)[0]}")
    project = Project(id=uuid.uuid4(), name=name, created_by=created_by)
    rls.use(db, project_id=project.id)  # the new rows are written inside the new project
    db.add(project)
    db.flush()  # gives the project its id and widget id
    db.add(ProjectSettings(project_id=project.id, **settings_values))
    db.flush()
    return project


def check_project_allowance(db: Session, user_id: uuid.UUID) -> None:
    """Raise if this account has created as many projects as it may. Call in the transaction that creates the project."""
    if not (limit := settings.limit_projects_per_account):
        return
    lock_until_commit(db, f"account:{user_id}")  # two requests at once cannot both take the last place
    # A database function, because the application role cannot see projects the person has since left.
    if db.scalar(text("SELECT app_projects_created_by(:creator)"), {"creator": user_id}) >= limit:
        raise ProjectError("project_limit", f"One account can create at most {limit} project{'s' if limit != 1 else ''}.")


def get_project(db: Session, project_id: uuid.UUID) -> Project | None:
    return db.get(Project, project_id)


def list_projects(db: Session) -> list[Project]:
    return list(db.scalars(select(Project).order_by(Project.created_at, Project.name)))


def get_settings(db: Session, project_id: uuid.UUID) -> ProjectSettings:
    """The project's settings row (created empty if an older project somehow has none)."""
    row = db.get(ProjectSettings, project_id)
    if row is None:
        row = ProjectSettings(project_id=project_id)
        db.add(row)
        db.flush()
    return row


def update_settings(db: Session, project_id: uuid.UUID, changes: dict[str, object]) -> ProjectSettings:
    """Change only the settings named in `changes`. A value of None clears a setting back to the platform default."""
    unknown = set(changes) - set(SETTINGS_FIELDS)
    if unknown:
        raise ProjectError("unknown_setting", f"Unknown setting: {sorted(unknown)[0]}")
    row = get_settings(db, project_id)
    for field, value in changes.items():
        setattr(row, field, value)
    row.updated_at = datetime.now(timezone.utc)
    db.flush()
    return row


def update_project(db: Session, project: Project, *, name: str | None = None, status: str | None = None) -> Project:
    if status is not None and status not in PROJECT_STATUSES:
        raise ProjectError("invalid_status", "Status must be 'active' or 'suspended'.")
    if name is not None:
        project.name = name
    if status is not None:
        project.status = status
    project.updated_at = datetime.now(timezone.utc)
    db.flush()
    return project


def rotate_widget_id(db: Session, project: Project) -> Project:
    """Give the project a NEW public widget id. The old id stops opening sessions at once (sessions already open keep
    working: they are tied to the project, not to the id). Use it when a widget id has been copied where it should not be."""
    project.public_widget_id = new_widget_id()
    project.updated_at = datetime.now(timezone.utc)
    db.flush()
    return project


def projects_of_user(db: Session, user_id: uuid.UUID) -> list[tuple[Project, str]]:
    """(project, role) for every project this person is a member of: nobody sees a project they do not belong to."""
    rows = db.execute(
        select(Project, ProjectMember.role)
        .join(ProjectMember, ProjectMember.project_id == Project.id)
        .where(ProjectMember.user_id == user_id)
        .order_by(Project.created_at, Project.name)
    ).all()
    return [(project, role) for project, role in rows]


def list_origins(db: Session, project_id: uuid.UUID) -> list[ProjectOrigin]:
    return list(db.scalars(select(ProjectOrigin).where(ProjectOrigin.project_id == project_id).order_by(ProjectOrigin.id)))


def add_origin(db: Session, project_id: uuid.UUID, raw_origin: str) -> ProjectOrigin:
    """Allow a website for this project. Another project may list the same one (the widget id tells them apart); listing
    it twice here is refused with `origin_taken`."""
    origin = normalize_origin(raw_origin)
    existing = db.scalar(select(ProjectOrigin).where(ProjectOrigin.project_id == project_id, ProjectOrigin.origin == origin))
    if existing is not None:
        raise ProjectError("origin_taken", "That website is already on the list.")
    row = ProjectOrigin(project_id=project_id, origin=origin)
    db.add(row)
    try:
        db.flush()
    except IntegrityError as exc:  # two requests at the same moment: the unique rule in the database decides
        raise ProjectError("origin_taken", "That website is already on the list.") from exc
    return row


def remove_origin(db: Session, project_id: uuid.UUID, origin_id: int) -> bool:
    """Remove an origin of THIS project. Returns False if there is no such origin in this project."""
    row = db.scalar(select(ProjectOrigin).where(ProjectOrigin.id == origin_id, ProjectOrigin.project_id == project_id))
    if row is None:
        return False
    # Chats already open on that website end too, not only new ones (D-101).
    db.execute(
        update(VisitorSession)
        .where(VisitorSession.project_id == project_id, VisitorSession.origin == row.origin, VisitorSession.expires_at > func.now())
        .values(expires_at=func.greatest(func.now() - text("interval '1 second'"), VisitorSession.created_at + text("interval '1 microsecond'")))
        .execution_options(synchronize_session=False)
    )
    db.delete(row)
    db.flush()
    return True
