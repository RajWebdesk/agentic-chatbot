"""Knowledge base endpoints: upload, list and delete a project's documents (Phase 5, task 5.1).

The file travels as the raw request body (no multipart form), so no extra package is needed:
    POST /api/knowledge/documents?filename=returns.pdf     body = the file's bytes

TEMPORARY (until login arrives in Phase 7): these endpoints exist only in development. Anyone who
can reach them could change the knowledge base, so outside development they answer 403.

The project comes from the backend (`get_current_project_id`), never from the request. AI
provider failures (busy, out of quota...) are turned into safe answers by the global handler in
`app/errors.py`, so they are not caught here.
"""

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.deps import get_current_project_id
from app.knowledge.documents import DocumentError
from app.knowledge.embeddings import EmbeddingService, get_embedding_service
from app.knowledge.service import delete_document, ingest_document, list_documents
from app.knowledge.storage import LocalFileStorage
from app.schemas import KnowledgeDocumentList, KnowledgeDocumentOut
from app.validators import reject_nul

logger = logging.getLogger(__name__)


def require_development() -> None:
    """TEMPORARY guard: there is no login yet, so the knowledge endpoints are development-only."""
    if settings.environment != "development":
        raise HTTPException(status_code=403, detail="Uploading documents is not available yet.")


router = APIRouter(prefix="/api/knowledge", dependencies=[Depends(require_development)])

# Same answer for "does not exist" and "belongs to another project".
DOCUMENT_NOT_FOUND = HTTPException(status_code=404, detail="Document not found")

_STATUS_FOR_CODE = {"too_large": 413, "duplicate": 409, "unsupported_type": 415}


def get_storage() -> LocalFileStorage:
    return LocalFileStorage(settings.knowledge_storage_dir)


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
    project_id: uuid.UUID = Depends(get_current_project_id),
    embedder: EmbeddingService = Depends(get_embedding_service),
    storage: LocalFileStorage = Depends(get_storage),
) -> KnowledgeDocumentOut:
    """Add one document: check it, read its text, split, embed and save it (all or nothing)."""
    try:
        reject_nul(filename)
    except ValueError:
        raise HTTPException(status_code=422, detail="The file name contains an unsupported character.") from None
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
    return KnowledgeDocumentOut.model_validate(document)


@router.get("/documents", response_model=KnowledgeDocumentList)
def get_documents(
    db: Session = Depends(get_db),
    project_id: uuid.UUID = Depends(get_current_project_id),
) -> KnowledgeDocumentList:
    documents = list_documents(db, project_id=project_id)
    return KnowledgeDocumentList(documents=[KnowledgeDocumentOut.model_validate(d) for d in documents])


@router.delete("/documents/{document_id}", status_code=204)
def remove_document(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    project_id: uuid.UUID = Depends(get_current_project_id),
    storage: LocalFileStorage = Depends(get_storage),
) -> Response:
    if not delete_document(db, project_id=project_id, document_id=document_id, storage=storage):
        raise DOCUMENT_NOT_FOUND
    return Response(status_code=204)
