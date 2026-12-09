"""Project management endpoints (Phase 6, tasks 6.2 and 6.3).

TEMPORARY (decision D-075): there is no login until Phase 7 and no role checks until Phase 6 step 4, so these
endpoints exist ONLY in development; anywhere else they answer 403. They are management endpoints, not the
customer chat path: the customer path never takes a project from the request (see `app/deps.py`).

    POST   /api/projects                           create a project (name, optional settings)
    GET    /api/projects                           list projects
    GET    /api/projects/{id}                      one project with its settings and allowed websites
    PATCH  /api/projects/{id}                      rename, or suspend / re-activate
    PATCH  /api/projects/{id}/settings             change only the settings that are sent (null = platform default)
    POST   /api/projects/{id}/origins              allow a website
    DELETE /api/projects/{id}/origins/{origin_id}  remove an allowed website
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import require_development
from app.project_schemas import (
    OriginCreate,
    OriginOut,
    ProjectCreate,
    ProjectDetail,
    ProjectList,
    ProjectOut,
    ProjectUpdate,
    SettingsIn,
    SettingsOut,
)
from app.projects import (
    ProjectError,
    add_origin,
    create_project,
    get_project,
    get_settings,
    list_origins,
    list_projects,
    remove_origin,
    update_project,
    update_settings,
)

router = APIRouter(prefix="/api/projects", dependencies=[Depends(require_development)])

PROJECT_NOT_FOUND = HTTPException(status_code=404, detail="Project not found")

_STATUS_FOR_CODE = {"origin_taken": 409}


def _problem(error: ProjectError) -> HTTPException:
    return HTTPException(status_code=_STATUS_FOR_CODE.get(error.code, 422), detail=error.message)


def _detail(db: Session, project) -> ProjectDetail:
    return ProjectDetail(
        **ProjectOut.model_validate(project).model_dump(),
        settings=SettingsOut.model_validate(get_settings(db, project.id)),
        origins=[OriginOut.model_validate(o) for o in list_origins(db, project.id)],
    )


def _existing(db: Session, project_id: uuid.UUID):
    project = get_project(db, project_id)
    if project is None:
        raise PROJECT_NOT_FOUND
    return project


@router.post("", response_model=ProjectDetail, status_code=201)
def create(body: ProjectCreate, db: Session = Depends(get_db)) -> ProjectDetail:
    values = body.settings.model_dump(exclude_unset=True) if body.settings else {}
    try:
        project = create_project(db, body.name, **values)
    except ProjectError as exc:
        raise _problem(exc) from exc
    db.commit()
    return _detail(db, project)


@router.get("", response_model=ProjectList)
def list_all(db: Session = Depends(get_db)) -> ProjectList:
    return ProjectList(projects=[ProjectOut.model_validate(p) for p in list_projects(db)])


@router.get("/{project_id}", response_model=ProjectDetail)
def read(project_id: uuid.UUID, db: Session = Depends(get_db)) -> ProjectDetail:
    return _detail(db, _existing(db, project_id))


@router.patch("/{project_id}", response_model=ProjectDetail)
def update(project_id: uuid.UUID, body: ProjectUpdate, db: Session = Depends(get_db)) -> ProjectDetail:
    project = _existing(db, project_id)
    try:
        update_project(db, project, name=body.name, status=body.status)
    except ProjectError as exc:
        raise _problem(exc) from exc
    db.commit()
    return _detail(db, project)


@router.patch("/{project_id}/settings", response_model=ProjectDetail)
def change_settings(project_id: uuid.UUID, body: SettingsIn, db: Session = Depends(get_db)) -> ProjectDetail:
    project = _existing(db, project_id)
    try:
        update_settings(db, project.id, body.model_dump(exclude_unset=True))
    except ProjectError as exc:
        raise _problem(exc) from exc
    db.commit()
    return _detail(db, project)


@router.post("/{project_id}/origins", response_model=OriginOut, status_code=201)
def allow_origin(project_id: uuid.UUID, body: OriginCreate, db: Session = Depends(get_db)) -> OriginOut:
    project = _existing(db, project_id)
    try:
        row = add_origin(db, project.id, body.origin)
    except ProjectError as exc:
        db.rollback()
        raise _problem(exc) from exc
    db.commit()
    return OriginOut.model_validate(row)


@router.delete("/{project_id}/origins/{origin_id}", status_code=204)
def forget_origin(project_id: uuid.UUID, origin_id: int, db: Session = Depends(get_db)) -> Response:
    project = _existing(db, project_id)
    if not remove_origin(db, project.id, origin_id):
        raise HTTPException(status_code=404, detail="Origin not found")
    db.commit()
    return Response(status_code=204)
