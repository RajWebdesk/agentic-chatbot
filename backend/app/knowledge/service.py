"""Adding, listing and removing a project's knowledge documents (Phase 5, tasks 5.1 to 5.8).

`ingest_document` is all-or-nothing, like a chat turn (D-054's rule that a failed turn saves
nothing): the file is checked, its text extracted and cut into pieces, and the pieces embedded
BEFORE anything is written. Then the document row, its pieces and the original file are saved
together. If anything fails, nothing is left behind and trying again is safe.

Every function takes `project_id` from the backend (never from the AI or the uploader) and
every query filters by it, so one project can never see, delete or duplicate-check against
another project's documents.
"""

import hashlib
import logging
import threading
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import rls
from app.config import settings
from app.knowledge.chunking import chunk_text
from app.knowledge.documents import DocumentError, extract_text, validate_upload
from app.knowledge.embeddings import EmbeddingService
from app.knowledge.storage import FileStorage
from app.models import KnowledgeChunk, KnowledgeDocument

logger = logging.getLogger(__name__)

_DUPLICATE = DocumentError("duplicate", "This file has already been uploaded.")
_READING = threading.Lock()  # one file is read at a time, so several large uploads cannot use up the memory together


def ingest_document(
    db: Session,
    *,
    project_id: uuid.UUID,
    filename: str | None,
    data: bytes,
    embedder: EmbeddingService,
    storage: FileStorage,
) -> KnowledgeDocument:
    """Validate, read, split, embed and save one uploaded file. Raises DocumentError if unusable
    (and the AI errors from the embedder if the provider fails). Commits on success."""
    upload = validate_upload(filename, data)
    digest = hashlib.sha256(data).hexdigest()
    already = db.scalar(
        select(KnowledgeDocument.id).where(
            KnowledgeDocument.project_id == project_id, KnowledgeDocument.content_sha256 == digest
        )
    )
    if already is not None:
        raise _DUPLICATE
    if limit := settings.limit_documents_per_project:
        held = db.scalar(select(func.count()).select_from(KnowledgeDocument).where(KnowledgeDocument.project_id == project_id))
        if held >= limit:
            raise DocumentError("too_many_documents", f"This project already has {held} documents. Delete one before adding another (the limit is {limit}).")

    db.commit()  # no connection is held while the file is read and embedded, which can take minutes
    with _READING:
        text = extract_text(upload, data)
        chunks = chunk_text(
            text,
            max_chars=settings.knowledge_chunk_chars,
            overlap=settings.knowledge_chunk_overlap_chars,
            max_chunks=settings.knowledge_max_chunks_per_document,
        )
    if not chunks:
        raise DocumentError("no_text", "No readable text was found in this file.")
    vectors = embedder.embed_documents([chunk.text for chunk in chunks])  # network call, before any write

    document = KnowledgeDocument(
        project_id=project_id,
        filename=upload.filename,
        title=upload.title[:200],
        kind=upload.kind,
        size_bytes=upload.size_bytes,
        content_sha256=digest,
        status="ready",
        chunk_count=len(chunks),
        embedding_model=embedder.model,
    )
    key: str | None = None
    try:
        db.add(document)
        db.flush()  # gives the document its id
        key = storage.key_for(project_id, document.id, upload.kind)
        document.storage_key = key
        db.add_all(
            KnowledgeChunk(
                document_id=document.id,
                project_id=project_id,
                chunk_index=chunk.index,
                heading=chunk.heading[:200] if chunk.heading else None,
                content=chunk.text,
                embedding=vector,
                embedding_model=embedder.model,
            )
            for chunk, vector in zip(chunks, vectors, strict=True)
        )
        db.flush()
        storage.save(key, data)
        db.commit()
    except IntegrityError:
        db.rollback()
        if key:
            _remove_file(storage, key)
        raise _DUPLICATE from None  # two identical uploads raced; the unique rule caught the second
    except Exception:
        db.rollback()
        if key:
            _remove_file(storage, key)
        raise
    logger.info(
        "knowledge document saved (project=%s, document=%s, kind=%s, chunks=%d)",
        project_id, document.id, document.kind, len(chunks),
    )
    return document


def _remove_file(storage: FileStorage, key: str) -> None:
    """Remove an original file after the database no longer points at it. A store that cannot be reached leaves the file
    behind (noted in the log by its ids); it must not turn a finished delete, or the real upload error, into another one."""
    try:
        storage.delete(key)
    except OSError as exc:
        logger.warning("could not remove stored file %s: %s", key, exc)


def list_documents(db: Session, *, project_id: uuid.UUID) -> list[KnowledgeDocument]:
    return list(
        db.scalars(
            select(KnowledgeDocument)
            .where(KnowledgeDocument.project_id == project_id)
            .order_by(KnowledgeDocument.created_at.desc(), KnowledgeDocument.id)
        )
    )


def delete_document(
    db: Session, *, project_id: uuid.UUID, document_id: uuid.UUID, storage: FileStorage
) -> bool:
    """Delete one of THIS project's documents (its pieces go with it). False if there is none."""
    document = db.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.id == document_id, KnowledgeDocument.project_id == project_id
        )
    )
    if document is None:
        return False
    key = document.storage_key
    db.delete(document)  # the database deletes its pieces (ON DELETE CASCADE)
    db.commit()
    if key:
        _remove_file(storage, key)
    logger.info("knowledge document deleted (project=%s, document=%s)", project_id, document_id)
    return True


def document_titles(db: Session, *, project_id: uuid.UUID, limit: int = 20) -> list[str]:
    """The names of this project's searchable documents, newest first (the assistant is told them, D-100)."""
    return list(
        db.scalars(
            select(KnowledgeDocument.title)
            .where(KnowledgeDocument.project_id == project_id, KnowledgeDocument.status == "ready")
            .order_by(KnowledgeDocument.created_at.desc(), KnowledgeDocument.id)
            .limit(limit)
        )
    )


def project_has_documents(project_id: uuid.UUID, session_factory=None) -> bool:
    """True if this project has at least one searchable document."""
    from app.db import SessionLocal  # imported here to keep this module free of a hard database dependency

    with (session_factory or SessionLocal)() as db:
        rls.use(db, project_id=project_id)
        return (
            db.scalar(
                select(KnowledgeDocument.id)
                .where(KnowledgeDocument.project_id == project_id, KnowledgeDocument.status == "ready")
                .limit(1)
            )
            is not None
        )
