"""Project management endpoints (Phase 6, tasks 6.2, 6.3, 6.9 and 6.10).

Who is calling comes from `get_current_user_id` (`app/deps.py`): a verified Neon Auth access token (Phase 7, D-082); in
development only, the `X-Dev-User-Id` header also works, so tests need no Neon Auth. Every endpoint checks the caller's ROLE in
the project first (`app/access.py`, decision D-076): a person who is not a member gets "not found", a member without the
permission gets "forbidden". They are management endpoints, not the customer chat path: the customer path never takes a
project from the request (see `app/deps.py`).

    POST   /api/projects                             create a project; the caller becomes its owner
    GET    /api/projects                             the projects the caller is a member of, with their role
    GET    /api/projects/{id}                        one project with settings, allowed websites and the caller's role (any member)
    PATCH  /api/projects/{id}                        rename (owner or admin); suspend or re-activate (owner)
    PATCH  /api/projects/{id}/settings               change settings (owner or admin; null = platform default)
    POST   /api/projects/{id}/widget-id/rotate       give the project a new public widget id (owner)
    POST   /api/projects/{id}/origins                allow a website (owner or admin)
    DELETE /api/projects/{id}/origins/{origin_id}    remove an allowed website (owner or admin)
    GET    /api/projects/{id}/members                the team (any member)
    POST   /api/projects/{id}/members                add a member (owner or admin; only an owner may add an owner)
    GET    /api/projects/{id}/invites                open invites (owner or admin)
    POST   /api/projects/{id}/invites                invite a person by email (owner or admin; only an owner may invite an owner)
    DELETE /api/projects/{id}/invites/{invite_id}    cancel an invite (same rules)
    PATCH  /api/projects/{id}/members/{user_id}      change a role (same rules; the last owner cannot be demoted)
    DELETE /api/projects/{id}/members/{user_id}      remove a member (same rules; the last owner cannot be removed)
"""

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.access import AccessError, Permission, authorize, forbidden, role_allows
from app import rls
from app.db import get_db
from app.deps import get_current_user_id
from app.invites import cancel_invite, create_invite, list_invites
from app.members import MemberError, add_member, change_role, grant_role, list_members, remove_member
from app.models import Project, User
from app.project_schemas import (
    InviteCreate,
    InviteList,
    InviteOut,
    MemberCreate,
    MemberList,
    MemberOut,
    MemberUpdate,
    OriginCreate,
    OriginOut,
    ProjectCreate,
    ProjectDetail,
    ProjectList,
    ProjectListItem,
    ProjectOut,
    ProjectUpdate,
    SettingsIn,
    SettingsOut,
)
from app.projects import (
    ProjectError,
    add_origin,
    check_project_allowance,
    create_project,
    get_settings,
    list_origins,
    projects_of_user,
    remove_origin,
    rotate_widget_id,
    update_project,
    update_settings,
)
from app.release import ReleasingRoute

router = APIRouter(prefix="/api/projects", route_class=ReleasingRoute)

logger = logging.getLogger(__name__)


def _audit(event: str, project_id: uuid.UUID, actor: uuid.UUID, **details) -> None:
    """One line for every change to who can reach a project. Ids and roles only, never an address or a name."""
    extra = " ".join(f"{key}={value}" for key, value in details.items())
    logger.info("access change: %s (project=%s, by=%s) %s", event, project_id, actor, extra)

_STATUS_FOR_CODE = {"origin_taken": 409, "project_limit": 403}


def _problem(error: ProjectError) -> HTTPException:
    return HTTPException(status_code=_STATUS_FOR_CODE.get(error.code, 422), detail=error.message)


def _denied(error: AccessError | MemberError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=error.message)


def _detail(db: Session, project: Project, role: str) -> ProjectDetail:
    return ProjectDetail(
        **ProjectOut.model_validate(project).model_dump(),
        settings=SettingsOut.model_validate(get_settings(db, project.id)),
        origins=[OriginOut.model_validate(o) for o in list_origins(db, project.id)],
        my_role=role,
    )


def _allowed(db: Session, project_id: uuid.UUID, user_id: uuid.UUID, permission: Permission) -> tuple[Project, str]:
    """The project and the caller's role, if the caller may do `permission` here. Raises 404 or 403 otherwise."""
    try:
        role = authorize(db, project_id, user_id, permission)
    except AccessError as exc:
        raise _denied(exc) from exc
    rls.use(db, project_id=project_id)  # allowed in: the database now shows this project's rows to this request
    project = db.get(Project, project_id)
    if project is None:  # a member of a project that no longer exists: same answer as "not a member"
        raise HTTPException(status_code=404, detail="Project not found")
    return project, role


@router.post("", response_model=ProjectDetail, status_code=201)
def create(body: ProjectCreate, db: Session = Depends(get_db), user_id: uuid.UUID = Depends(get_current_user_id)) -> ProjectDetail:
    values = body.settings.model_dump(exclude_unset=True) if body.settings else {}
    try:
        check_project_allowance(db, user_id)
        project = create_project(db, body.name, created_by=user_id, **values)
    except ProjectError as exc:
        raise _problem(exc) from exc
    grant_role(db, project.id, user_id, "owner")  # whoever creates a project owns it
    db.commit()
    return _detail(db, project, "owner")


@router.get("", response_model=ProjectList)
def list_mine(db: Session = Depends(get_db), user_id: uuid.UUID = Depends(get_current_user_id)) -> ProjectList:
    return ProjectList(
        projects=[ProjectListItem(**ProjectOut.model_validate(p).model_dump(), my_role=role) for p, role in projects_of_user(db, user_id)]
    )


@router.get("/{project_id}", response_model=ProjectDetail)
def read(project_id: uuid.UUID, db: Session = Depends(get_db), user_id: uuid.UUID = Depends(get_current_user_id)) -> ProjectDetail:
    project, role = _allowed(db, project_id, user_id, Permission.VIEW_PROJECT)
    return _detail(db, project, role)


@router.patch("/{project_id}", response_model=ProjectDetail)
def update(
    project_id: uuid.UUID, body: ProjectUpdate, db: Session = Depends(get_db), user_id: uuid.UUID = Depends(get_current_user_id)
) -> ProjectDetail:
    project, role = _allowed(db, project_id, user_id, Permission.VIEW_PROJECT)
    # Each field has its own permission; nothing is changed unless EVERY field sent is allowed.
    if body.name is not None and not role_allows(role, Permission.EDIT_SETTINGS):
        raise _denied(forbidden())
    if body.status is not None and not role_allows(role, Permission.MANAGE_PROJECT):
        raise _denied(forbidden())
    try:
        update_project(db, project, name=body.name, status=body.status)
    except ProjectError as exc:
        raise _problem(exc) from exc
    db.commit()
    _audit("project updated", project_id, user_id, **body.model_dump(exclude_unset=True, include={"status"}))
    return _detail(db, project, role)


@router.patch("/{project_id}/settings", response_model=ProjectDetail)
def change_settings(
    project_id: uuid.UUID, body: SettingsIn, db: Session = Depends(get_db), user_id: uuid.UUID = Depends(get_current_user_id)
) -> ProjectDetail:
    project, role = _allowed(db, project_id, user_id, Permission.EDIT_SETTINGS)
    try:
        update_settings(db, project.id, body.model_dump(exclude_unset=True))
    except ProjectError as exc:
        raise _problem(exc) from exc
    db.commit()
    return _detail(db, project, role)


@router.post("/{project_id}/widget-id/rotate", response_model=ProjectDetail)
def rotate(project_id: uuid.UUID, db: Session = Depends(get_db), user_id: uuid.UUID = Depends(get_current_user_id)) -> ProjectDetail:
    project, role = _allowed(db, project_id, user_id, Permission.MANAGE_PROJECT)
    rotate_widget_id(db, project)
    db.commit()
    _audit("widget id replaced", project_id, user_id)
    return _detail(db, project, role)


@router.post("/{project_id}/origins", response_model=OriginOut, status_code=201)
def allow_origin(
    project_id: uuid.UUID, body: OriginCreate, db: Session = Depends(get_db), user_id: uuid.UUID = Depends(get_current_user_id)
) -> OriginOut:
    project, _ = _allowed(db, project_id, user_id, Permission.EDIT_SETTINGS)
    try:
        row = add_origin(db, project.id, body.origin)
    except ProjectError as exc:
        db.rollback()
        raise _problem(exc) from exc
    db.commit()
    _audit("website allowed", project_id, user_id, origin_id=row.id)
    return OriginOut.model_validate(row)


@router.delete("/{project_id}/origins/{origin_id}", status_code=204)
def forget_origin(
    project_id: uuid.UUID, origin_id: int, db: Session = Depends(get_db), user_id: uuid.UUID = Depends(get_current_user_id)
) -> Response:
    project, _ = _allowed(db, project_id, user_id, Permission.EDIT_SETTINGS)
    if not remove_origin(db, project.id, origin_id):
        raise HTTPException(status_code=404, detail="Origin not found")
    db.commit()
    _audit("website removed", project_id, user_id, origin_id=origin_id)
    return Response(status_code=204)


@router.get("/{project_id}/members", response_model=MemberList)
def members(project_id: uuid.UUID, db: Session = Depends(get_db), user_id: uuid.UUID = Depends(get_current_user_id)) -> MemberList:
    project, _ = _allowed(db, project_id, user_id, Permission.VIEW_PROJECT)
    rows = list_members(db, project.id)
    emails = dict(db.execute(select(User.id, User.email).where(User.id.in_([m.user_id for m in rows]))).all())
    return MemberList(members=[MemberOut.model_validate(m).model_copy(update={"email": emails.get(m.user_id)}) for m in rows])


@router.get("/{project_id}/invites", response_model=InviteList)
def open_invites(project_id: uuid.UUID, db: Session = Depends(get_db), user_id: uuid.UUID = Depends(get_current_user_id)) -> InviteList:
    project, _ = _allowed(db, project_id, user_id, Permission.MANAGE_MEMBERS)
    return InviteList(invites=[InviteOut.model_validate(i) for i in list_invites(db, project.id)])


@router.post("/{project_id}/invites", response_model=InviteOut, status_code=201)
def invite_by_email(
    project_id: uuid.UUID, body: InviteCreate, db: Session = Depends(get_db), user_id: uuid.UUID = Depends(get_current_user_id)
) -> InviteOut:
    project, role = _allowed(db, project_id, user_id, Permission.MANAGE_MEMBERS)
    try:
        row = create_invite(db, project.id, role, user_id, body.email, body.role)
    except MemberError as exc:
        db.rollback()
        raise _denied(exc) from exc
    db.commit()
    _audit("invitation sent", project_id, user_id, invite=row.id, role=row.role)
    return InviteOut.model_validate(row)


@router.delete("/{project_id}/invites/{invite_id}", status_code=204)
def cancel(
    project_id: uuid.UUID, invite_id: uuid.UUID, db: Session = Depends(get_db), user_id: uuid.UUID = Depends(get_current_user_id)
) -> Response:
    project, role = _allowed(db, project_id, user_id, Permission.MANAGE_MEMBERS)
    try:
        cancel_invite(db, project.id, role, invite_id)
    except MemberError as exc:
        db.rollback()
        raise _denied(exc) from exc
    db.commit()
    _audit("invitation cancelled", project_id, user_id, invite=invite_id)
    return Response(status_code=204)


@router.post("/{project_id}/members", response_model=MemberOut, status_code=201)
def invite(
    project_id: uuid.UUID, body: MemberCreate, db: Session = Depends(get_db), user_id: uuid.UUID = Depends(get_current_user_id)
) -> MemberOut:
    project, role = _allowed(db, project_id, user_id, Permission.MANAGE_MEMBERS)
    try:
        row = add_member(db, project.id, role, body.user_id, body.role)
    except MemberError as exc:
        db.rollback()
        raise _denied(exc) from exc
    db.commit()
    _audit("member added", project_id, user_id, member=body.user_id, role=body.role)
    return MemberOut.model_validate(row)


@router.patch("/{project_id}/members/{member_id}", response_model=MemberOut)
def set_role(
    project_id: uuid.UUID,
    member_id: uuid.UUID,
    body: MemberUpdate,
    db: Session = Depends(get_db),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> MemberOut:
    project, role = _allowed(db, project_id, user_id, Permission.MANAGE_MEMBERS)
    try:
        row = change_role(db, project.id, role, member_id, body.role)
    except MemberError as exc:
        db.rollback()
        raise _denied(exc) from exc
    db.commit()
    _audit("role changed", project_id, user_id, member=member_id, role=body.role)
    return MemberOut.model_validate(row)


@router.delete("/{project_id}/members/{member_id}", status_code=204)
def dismiss(
    project_id: uuid.UUID, member_id: uuid.UUID, db: Session = Depends(get_db), user_id: uuid.UUID = Depends(get_current_user_id)
) -> Response:
    project, role = _allowed(db, project_id, user_id, Permission.MANAGE_MEMBERS)
    try:
        remove_member(db, project.id, role, member_id)
    except MemberError as exc:
        db.rollback()
        raise _denied(exc) from exc
    db.commit()
    _audit("member removed", project_id, user_id, member=member_id)
    return Response(status_code=204)
