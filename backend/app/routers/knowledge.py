"""Knowledge base endpoints: upload, list and delete a project's documents (Phase 5 task 5.1; Phase 7 task 7.7).

The file travels as the raw request body (no multipart form), so no extra package is needed:
    POST   /api/projects/{id}/knowledge/documents?filename=returns.pdf     body = the file's bytes   (owner or admin)
    GET    /api/projects/{id}/knowledge/documents                          (any member)
    DELETE /api/projects/{id}/knowledge/documents/{document_id}            (owner or admin)

The caller must be signed in (`get_current_user_id`) and hold the permission in THAT project (`app/access.py`, D-076): a
person who is not a member gets "not found", a member without the permission gets "forbidden". The check runs BEFORE the
file is read. AI provider failures (busy, out of quota...) are turned into safe answers by the global handler in
`app/errors.py`, so they are not caught here.
"""

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.access import Permission
from app.deps import allowed_in_project
from app.knowledge.documents import DocumentError
from app.knowledge.embeddings import EmbeddingService, get_embedding_service
from app.knowledge.service import delete_document, ingest_document, list_documents
from app.knowledge.storage import FileStorage, StorageError, from_settings
from app.release import ReleasingRoute
from app.schemas import KnowledgeDocumentList, KnowledgeDocumentOut
from app.validators import reject_nul

logger = logging.getLogger(__name__)


router = APIRouter(prefix="/api/projects/{project_id}/knowledge", route_class=ReleasingRoute)

# Same answer for "does not exist" and "belongs to another project".
DOCUMENT_NOT_FOUND = HTTPException(status_code=404, detail="Document not found")

_STATUS_FOR_CODE = {"too_large": 413, "duplicate": 409, "unsupported_type": 415}


def get_storage() -> FileStorage:
    return from_settings(settings)


def _document_problem(error: DocumentError) -> HTTPException:
    return HTTPException(status_code=_STATUS_FOR_CODE.get(error.code, 422), detail=error.message)


def _too_large() -> HTTPException:
    return _document_problem(
        DocumentError("too_large", f"The file is too large. The limit is {settings.knowledge_max_file_bytes // 1_000_000} MB.")
    )


async def _read_body_with_limit(request: Request, limit: int) -> bytes:
    """Read the request body, but stop as soon as it is bigger than `limit` (nothing huge is kept)."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise _too_large()
    body = bytearray()
    async for part in request.stream():
        body += part
        if len(body) > limit:
            raise _too_large()
    return bytes(body)


@router.post("/documents", response_model=KnowledgeDocumentOut, status_code=201)
async def upload_document(
    request: Request,
    filename: str = Query(min_length=1, max_length=255),
    db: Session = Depends(get_db),
    project_id: uuid.UUID = Depends(allowed_in_project(Permission.MANAGE_KNOWLEDGE)),
    embedder: EmbeddingService = Depends(get_embedding_service),
    storage: FileStorage = Depends(get_storage),
) -> KnowledgeDocumentOut:
    """Add one document: check it, read its text, split, embed and save it (all or nothing)."""
    try:
        reject_nul(filename)
    except ValueError:
        raise HTTPException(status_code=422, detail="The file name contains an unsupported character.") from None
    db.rollback()  # no connection is held while the file arrives
    data = await _read_body_with_limit(request, settings.knowledge_max_file_bytes)
    try:
        # Reading, embedding (a network call) and saving take a while: keep them off the event loop.
        document = await run_in_threadpool(
            ingest_document,
            db,
            project_id=project_id,
            filename=filename,
            data=data,
            embedder=embedder,
            storage=storage,
        )
    except DocumentError as error:
        raise _document_problem(error) from None
    except StorageError as error:
        logger.error("could not store an uploaded document: %s", error)
        raise HTTPException(status_code=503, detail="The file could not be saved right now. Try again in a moment.") from None
    return KnowledgeDocumentOut.model_validate(document)


@router.get("/documents", response_model=KnowledgeDocumentList)
def get_documents(
    db: Session = Depends(get_db),
    project_id: uuid.UUID = Depends(allowed_in_project(Permission.VIEW_PROJECT)),
) -> KnowledgeDocumentList:
    documents = list_documents(db, project_id=project_id)
    return KnowledgeDocumentList(documents=[KnowledgeDocumentOut.model_validate(d) for d in documents])


@router.delete("/documents/{document_id}", status_code=204)
def remove_document(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    project_id: uuid.UUID = Depends(allowed_in_project(Permission.MANAGE_KNOWLEDGE)),
    storage: FileStorage = Depends(get_storage),
) -> Response:
    if not delete_document(db, project_id=project_id, document_id=document_id, storage=storage):
        raise DOCUMENT_NOT_FOUND
    return Response(status_code=204)
