"""Project invitations (Phase 7, task 7.10; decision D-082).

An owner or admin invites a person BY EMAIL with a role. When that person signs in with a VERIFIED email that matches an open
invite, they become a member and the invite is deleted (single use). Invites expire after `INVITE_LIFETIME` and can be
cancelled. The rules about who may invite whom are the member rules (`app/members.py`): only an owner may invite an owner.
Functions change the session they are given and do not commit: the caller does.

Email is never a way in by itself: acceptance needs the account's email AND a trusted sign-in provider confirming that the
person owns it (`app/auth.py`, `email_is_confirmed`), so typing someone else's address into a sign-up form gives nothing.
"""

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import rls
from app.members import MemberError, _check_actor, _check_role_name
from app.models import ProjectInvite, ProjectMember, User

INVITE_LIFETIME = timedelta(days=14)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clean_email(email: str) -> str:
    return email.strip().lower()


def list_invites(db: Session, project_id: uuid.UUID) -> list[ProjectInvite]:
    """The OPEN invites of a project (expired ones are not shown)."""
    return list(
        db.scalars(
            select(ProjectInvite)
            .where(ProjectInvite.project_id == project_id, ProjectInvite.expires_at > _now())
            .order_by(ProjectInvite.created_at, ProjectInvite.id)
        )
    )


def create_invite(
    db: Session, project_id: uuid.UUID, actor_role: str | None, actor_id: uuid.UUID, email: str, role: str
) -> ProjectInvite:
    _check_role_name(role)
    _check_actor(actor_role, target_role=role)
    address = _clean_email(email)
    already_member = db.scalar(
        select(ProjectMember.user_id)
        .join(User, User.id == ProjectMember.user_id)
        .where(ProjectMember.project_id == project_id, func.lower(User.email) == address)
    )
    if already_member is not None:
        raise MemberError("member_exists", "That person is already a member of this project.", 409)
    # An expired invite for the same address is simply replaced.
    db.execute(
        delete(ProjectInvite).where(
            ProjectInvite.project_id == project_id, func.lower(ProjectInvite.email) == address, ProjectInvite.expires_at <= _now()
        )
    )
    invite = ProjectInvite(project_id=project_id, email=address, role=role, invited_by=actor_id, expires_at=_now() + INVITE_LIFETIME)
    db.add(invite)
    try:
        db.flush()
    except IntegrityError as exc:
        raise MemberError("invite_exists", "That person has already been invited.", 409) from exc
    return invite


def cancel_invite(db: Session, project_id: uuid.UUID, actor_role: str | None, invite_id: uuid.UUID) -> None:
    invite = db.scalar(select(ProjectInvite).where(ProjectInvite.id == invite_id, ProjectInvite.project_id == project_id))
    if invite is None:
        raise MemberError("invite_not_found", "Invite not found.", 404)
    _check_actor(actor_role, target_role=None, current_role=invite.role)  # an admin cannot cancel an owner invite
    db.delete(invite)
    db.flush()


def has_open_invite(db: Session, email: str) -> bool:
    """Whether anything is waiting for this address (only then is it worth confirming that the person owns it)."""
    address = _clean_email(email)
    return db.scalar(
        select(ProjectInvite.id).where(func.lower(ProjectInvite.email) == address, ProjectInvite.expires_at > _now()).limit(1)
    ) is not None


def accept_invites(db: Session, user: User, *, email_verified: bool) -> int:
    """Turn every open invite for this person's verified email into a membership. Returns how many were accepted.

    A person who is already a member keeps the role they have (an invite never demotes or promotes). Expired invites are
    not accepted. Called when a person signs in.
    """
    if not email_verified or not user.email:
        return 0
    address = _clean_email(user.email)
    invites = db.scalars(
        select(ProjectInvite).where(func.lower(ProjectInvite.email) == address, ProjectInvite.expires_at > _now()).with_for_update()
    ).all()
    accepted = 0
    for invite in invites:
        with rls.project(db, invite.project_id):  # the membership and the used invitation both belong to that project
            if db.get(ProjectMember, (invite.project_id, user.id)) is None:
                db.add(ProjectMember(project_id=invite.project_id, user_id=user.id, role=invite.role))
                accepted += 1
            db.delete(invite)
            db.flush()
    return accepted
