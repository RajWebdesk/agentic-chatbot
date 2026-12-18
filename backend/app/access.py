"""Who may do what inside a project: roles and permission checks (Phase 6, tasks 6.9 and 6.10; decision D-076).

Three roles (`project_members.role`): owner, admin, staff. Each permission below is allowed for a fixed set of roles; the
table is the one in docs/PHASE6_DESIGN.md section 3. Every management endpoint calls `authorize` BEFORE it does anything.

Two answers, on purpose:
  * a person who is NOT a member of the project (or the project does not exist) gets "not found": nothing reveals which
    project ids exist;
  * a member who lacks the permission gets "forbidden".

There is no login until Phase 7: who the person is comes from a development-only header (`app/deps.py`), so these
checks are tested with made-up user ids. The checks themselves do not change when real login arrives.
"""

import uuid
from enum import Enum

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ProjectMember


class Permission(str, Enum):
    # See the project, its settings, its websites and its team; read conversations and usage (`routers/insights.py`).
    VIEW_PROJECT = "view_project"
    MANAGE_KNOWLEDGE = "manage_knowledge"  # upload and delete knowledge documents (dashboard, Phase 7)
    EDIT_SETTINGS = "edit_settings"  # settings, allowed websites, project name
    MANAGE_STORE = "manage_store"  # connect or change the store connection (dashboard, Phase 7)
    MANAGE_MEMBERS = "manage_members"  # add, remove and change members (admins may not touch owners: app/members.py)
    HANDLE_REQUESTS = "handle_requests"  # mark support requests handled and return requests reviewed (every role)
    MANAGE_PROJECT = "manage_project"  # rotate the widget id, suspend or re-activate (and later delete) the project


_ALL = frozenset(Permission)
_ADMIN = _ALL - {Permission.MANAGE_PROJECT}
_STAFF = frozenset({Permission.VIEW_PROJECT, Permission.HANDLE_REQUESTS})

ROLE_PERMISSIONS: dict[str, frozenset[Permission]] = {
    "owner": _ALL,
    "admin": _ADMIN,
    "staff": _STAFF,
}


class AccessError(Exception):
    """A person may not do this. `status` is the HTTP status; `message` is safe to show."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


def project_not_found() -> AccessError:
    return AccessError("Project not found", 404)


def forbidden() -> AccessError:
    return AccessError("You do not have permission to do that.", 403)


def role_allows(role: str | None, permission: Permission) -> bool:
    """Does this role have the permission? An unknown role or no role has none (fail closed)."""
    return permission in ROLE_PERMISSIONS.get(role or "", frozenset())


def role_of(db: Session, project_id: uuid.UUID, user_id: uuid.UUID) -> str | None:
    """The person's role in THIS project, or None if they are not a member."""
    return db.scalar(
        select(ProjectMember.role).where(ProjectMember.project_id == project_id, ProjectMember.user_id == user_id)
    )


def authorize(db: Session, project_id: uuid.UUID, user_id: uuid.UUID, permission: Permission) -> str:
    """Return the person's role if they may do this in this project; otherwise raise AccessError.

    Not a member (or no such project): 404. A member without the permission: 403.
    """
    role = role_of(db, project_id, user_id)
    if role is None:
        raise project_not_found()
    if not role_allows(role, permission):
        raise forbidden()
    return role
