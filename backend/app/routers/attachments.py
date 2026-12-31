"""Sending a file in the chat, and the team downloading it (app/attachments.py).

    POST /api/attachments?filename=...&conversation_id=...     the customer; the file is the request body
    GET  /api/projects/{project_id}/attachments/{attachment_id}   a signed-in member of that project

Both answer 404 while ATTACHMENTS_ENABLED is off.
"""

import base64
import logging
import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.access import Permission
from app.agent.reply_info import build_reply_info
from app.agent.file_reading import read_file
from app.ai.base import AIService
from app.ai.factory import get_ai_service
from app.ai.types import AIServiceError
from app.attachments import AttachmentError, Upload, discard, record_upload, save_for_the_team, store_upload
from app.config import settings
from app.db import get_db
from app.deps import allowed_in_project, get_project_context
from app.knowledge.storage import FileStorage, StorageError
from app.limits import check_message_allowed
from app.models import ChatAttachment, Message
from app.project_context import ProjectContext
from app.release import ReleasingRoute
from app.routers.chat import SentFile, _conversation_exists, take_turn
from app.routers.knowledge import get_storage
from app.schemas import ChatResponse, MessageOut, ReplyOut
from app.validators import reject_nul

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", route_class=ReleasingRoute)

OFF = HTTPException(status_code=404, detail="Not Found")


async def _read_body(request: Request, limit: int) -> bytes:
    """Read the file, stopping as soon as it is bigger than allowed."""
    too_large = HTTPException(status_code=413, detail=f"That file is too big. The most is {limit / 1_000_000:g} MB.")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise too_large
    body = bytearray()
    async for part in request.stream():
        body += part
        if len(body) > limit:
            raise too_large
    return bytes(body)


@router.post("/attachments", response_model=ChatResponse, status_code=201)
async def send_attachment(
    request: Request,
    filename: str = Query(min_length=1, max_length=255),
    conversation_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    visitor: ProjectContext = Depends(get_project_context),  # the project and visitor come from the signed session only
    storage: FileStorage = Depends(get_storage),
    ai: AIService = Depends(get_ai_service),
) -> ChatResponse:
    if not settings.attachments_enabled:
        raise OFF
    try:
        reject_nul(filename)
    except ValueError:
        raise HTTPException(status_code=422, detail="The file name contains an unsupported character.") from None
    # An upload counts like a message for the rate limits, and is refused before the file is read.
    await run_in_threadpool(check_message_allowed, db, visitor.project_id, visitor.session_id)
    data = await _read_body(request, settings.attachment_max_bytes)

    def answer() -> ChatResponse:
        if conversation_id is not None and not _conversation_exists(db, visitor, conversation_id):
            raise LookupError("not this visitor's conversation")  # before any storage or AI cost
        upload = store_upload(
            db,
            storage,
            project_id=visitor.project_id,
            session_id=visitor.session_id,
            filename=filename,
            data=data,
            support_email=visitor.support_email,
        )
        try:
            unreadable = False
            if settings.attachments_ai_read:
                try:
                    return _answer_about(db, visitor, ai, upload, data, conversation_id)
                except _Unreadable:
                    unreadable = True
                except AIServiceError as error:  # a busy or failing AI must not lose the customer's file
                    logger.warning("could not answer about a customer file (%s); passing it to the team", type(error).__name__)
                    db.rollback()
            saved_in, user_row, reply_row = save_for_the_team(
                db,
                upload,
                project_id=visitor.project_id,
                session_id=visitor.session_id,
                conversation_id=conversation_id,
                support_email=visitor.support_email,
                unreadable=unreadable,
            )
        except Exception:
            db.rollback()
            discard(storage, upload)
            raise
        db.refresh(user_row)
        db.refresh(reply_row)
        reply = MessageOut.model_validate(reply_row)
        reply.reply = ReplyOut(kind=build_reply_info(reply_row.content, [], notice=False).kind.value)
        out = ChatResponse(conversation_id=saved_in, user_message=MessageOut.model_validate(user_row), assistant_message=reply)
        db.commit()  # an async route gives its connection back itself (app/release.py)
        return out

    try:
        return await run_in_threadpool(answer)
    except AttachmentError as error:
        raise HTTPException(status_code=error.status, detail=error.message) from None
    except LookupError:
        raise HTTPException(status_code=404, detail="Conversation not found") from None
    except StorageError as error:
        logger.error("could not store a customer file: %s", error)
        raise HTTPException(status_code=503, detail="The file could not be saved right now. Try again in a moment.") from None


class _Unreadable(Exception):
    pass


def _answer_about(
    db: Session, visitor: ProjectContext, ai: AIService, upload: Upload, data: bytes, conversation_id: uuid.UUID | None
) -> ChatResponse:
    """Read the file and let the assistant answer about it, through the same checks as a typed message."""
    db.commit()  # no connection is held while the file is read
    reading = read_file(ai, data=data, kind=upload.kind, content_type=upload.content_type, filename=upload.filename)
    if reading is None:
        raise _Unreadable

    def record(session: Session, message: Message, _conversation_id: uuid.UUID) -> None:
        record_upload(
            session, upload, project_id=visitor.project_id, session_id=visitor.session_id, message=message, support_email=visitor.support_email
        )

    photo = None
    if upload.kind not in ("pdf", "docx"):
        photo = f"data:{upload.content_type};base64,{base64.b64encode(data).decode('ascii')}"
    out = take_turn(db, visitor, ai, upload.message, conversation_id, sent_file=SentFile(reading, record, photo))
    db.commit()
    return out


@router.get("/projects/{project_id}/attachments/{attachment_id}", response_class=Response)
def download_attachment(
    attachment_id: uuid.UUID,
    project_id: uuid.UUID = Depends(allowed_in_project(Permission.VIEW_PROJECT)),
    db: Session = Depends(get_db),
    storage: FileStorage = Depends(get_storage),
) -> Response:
    if not settings.attachments_enabled:
        raise OFF
    row = db.scalar(select(ChatAttachment).where(ChatAttachment.id == attachment_id, ChatAttachment.project_id == project_id))
    if row is None:
        raise HTTPException(status_code=404, detail="File not found")
    db.commit()  # no connection is held while the file is fetched (the loaded row stays usable)
    try:
        data = storage.read(row.storage_key)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="This file is no longer stored.") from None
    except StorageError as error:
        logger.error("could not read a customer file: %s", error)
        raise HTTPException(status_code=503, detail="The file could not be opened right now. Try again in a moment.") from None
    return Response(
        content=data,
        media_type=row.content_type,  # decided from the bytes at upload
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(row.filename)}",  # always saved, never shown as a page
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
