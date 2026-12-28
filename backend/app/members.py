"""Project members: adding, changing and removing the people who manage a project (Phase 6, task 6.9; decision D-076).

Rules enforced here (so the API and the operator script obey the same ones):
  * only an owner or an admin may manage members (`Permission.MANAGE_MEMBERS`);
  * an ADMIN may not add an owner, make anyone an owner, or change or remove an owner: only an owner may;
  * a project always keeps at least ONE owner: the last owner cannot be removed or demoted;
  * a person's open invitations are cancelled when they lose the right to send them, so someone being dismissed cannot
    leave themselves a way back in (D-099).

`actor_role` is the role of the person doing the change, already worked out by `app.access.authorize`. Functions change
the session they are given and do not commit: the caller does.
"""

import uuid

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.access import Permission, role_allows
from app.models import MEMBER_ROLES, ProjectInvite, ProjectMember


class MemberError(Exception):
    """A membership rule was broken. `code` is stable; `message` is safe to show; `status` is the HTTP status."""

    def __init__(self, code: str, message: str, status: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _forbidden() -> MemberError:
    return MemberError("forbidden", "You do not have permission to do that.", 403)


def _check_role_name(role: str) -> None:
    if role not in MEMBER_ROLES:
        raise MemberError("invalid_role", "Role must be owner, admin or staff.", 422)


def _check_actor(actor_role: str | None, *, target_role: str | None, current_role: str | None = None) -> None:
    """The person may manage members at all, and an admin may not touch owners."""
    if not role_allows(actor_role, Permission.MANAGE_MEMBERS):
        raise _forbidden()
    if actor_role != "owner" and "owner" in (target_role, current_role):
        raise _forbidden()


def _cancel_invites_beyond(db: Session, project_id: uuid.UUID, user_id: uuid.UUID, role: str | None) -> None:
    """Delete the open invitations this person sent that `role` (None: no longer a member) could not send."""
    query = delete(ProjectInvite).where(ProjectInvite.project_id == project_id, ProjectInvite.invited_by == user_id)
    if role_allows(role, Permission.MANAGE_MEMBERS):
        if role == "owner":
            return
        query = query.where(ProjectInvite.role == "owner")  # an admin may not invite owners
    db.execute(query)


def list_members(db: Session, project_id: uuid.UUID) -> list[ProjectMember]:
    return list(
        db.scalars(select(ProjectMember).where(ProjectMember.project_id == project_id).order_by(ProjectMember.created_at, ProjectMember.user_id))
    )


def _get_member(db: Session, project_id: uuid.UUID, user_id: uuid.UUID) -> ProjectMember:
    row = db.get(ProjectMember, (project_id, user_id))
    if row is None:
        raise MemberError("member_not_found", "That person is not a member of this project.", 404)
    return row


def _owner_count_locked(db: Session, project_id: uuid.UUID) -> int:
    """How many owners the project has. The owner rows are locked until the transaction ends, so two people cannot
    remove the last two owners at the same moment."""
    owners = db.scalars(
        select(ProjectMember).where(ProjectMember.project_id == project_id, ProjectMember.role == "owner").with_for_update()
    ).all()
    return len(owners)


def _refuse_if_last_owner(db: Session, project_id: uuid.UUID, member: ProjectMember) -> None:
    if member.role == "owner" and _owner_count_locked(db, project_id) <= 1:
        raise MemberError("last_owner", "A project must keep at least one owner.", 409)


def add_member(db: Session, project_id: uuid.UUID, actor_role: str | None, user_id: uuid.UUID, role: str) -> ProjectMember:
    _check_role_name(role)
    _check_actor(actor_role, target_role=role)
    if db.get(ProjectMember, (project_id, user_id)) is not None:
        raise MemberError("member_exists", "That person is already a member of this project.", 409)
    row = ProjectMember(project_id=project_id, user_id=user_id, role=role)
    db.add(row)
    db.flush()
    return row


def change_role(db: Session, project_id: uuid.UUID, actor_role: str | None, user_id: uuid.UUID, new_role: str) -> ProjectMember:
    _check_role_name(new_role)
    row = _get_member(db, project_id, user_id)
    _check_actor(actor_role, target_role=new_role, current_role=row.role)
    if row.role == new_role:
        return row
    if new_role != "owner":
        _refuse_if_last_owner(db, project_id, row)
    row.role = new_role
    _cancel_invites_beyond(db, project_id, user_id, new_role)
    db.flush()
    return row


def remove_member(db: Session, project_id: uuid.UUID, actor_role: str | None, user_id: uuid.UUID) -> None:
    row = _get_member(db, project_id, user_id)
    _check_actor(actor_role, target_role=None, current_role=row.role)
    _refuse_if_last_owner(db, project_id, row)
    db.delete(row)
    _cancel_invites_beyond(db, project_id, user_id, None)
    db.flush()


def grant_role(db: Session, project_id: uuid.UUID, user_id: uuid.UUID, role: str) -> ProjectMember:
    """For the trusted OPERATOR script (development bootstrap, `scripts/manage_members.py`): give a person a role, adding
    them if needed, with no actor rules. The last owner still cannot be demoted."""
    _check_role_name(role)
    row = db.get(ProjectMember, (project_id, user_id))
    if row is None:
        row = ProjectMember(project_id=project_id, user_id=user_id, role=role)
        db.add(row)
    elif row.role != role:
        if role != "owner":
            _refuse_if_last_owner(db, project_id, row)
        row.role = role
    db.flush()
    return row
