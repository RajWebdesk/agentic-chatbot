"""Files a customer sends in the chat for the team to check: a bill, a receipt, a photo of a fault.

The assistant reads them only when ATTACHMENTS_AI_READ is on (app/agent/file_reading.py). What is safe about a file is decided here, from its bytes:

  * only JPEG, PNG, WEBP, PDF and DOCX are accepted (never HTML, SVG, programs, old Word files or Word files with macros);
  * the content type and the extension come from the bytes, never from what the browser or the file name claimed;
  * the storage key is built from ids, never from the file name (app/knowledge/storage.py);
  * the team can only download a file (never opened as a page), after the usual permission check.

There is NO virus scan. Staff should treat a customer's file like any email attachment.
"""

import io
import logging
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.knowledge.storage import FileStorage
from app.limits import lock_until_commit
from app.models import ChatAttachment, Conversation, Message, SupportRequest
from app.moderation import mask_abuse
from app.privacy import mask_card_numbers

logger = logging.getLogger(__name__)

DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
CONTENT_TYPES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp", "pdf": "application/pdf", "docx": DOCX_TYPE}
_EXTENSIONS = {"jpg": (".jpg", ".jpeg"), "png": (".png",), "webp": (".webp",), "pdf": (".pdf",), "docx": (".docx",)}

WRONG_TYPE = "Please send a photo (JPG, PNG or WEBP), a PDF or a Word file (DOCX)."
SUPPORT_REASON = "The customer sent a file for the team to check."


class AttachmentError(Exception):
    """A file that cannot be taken. `status` is the HTTP status; `message` is safe to show to the customer."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.message, self.status = message, status


def _is_docx(data: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()  # the list of names only: nothing is unpacked
    except (zipfile.BadZipFile, ValueError, NotImplementedError, OSError):
        return False
    macros = any(name.lower().endswith("vbaproject.bin") for name in names)
    return "[Content_Types].xml" in names and "word/document.xml" in names and not macros


def detect_kind(data: bytes) -> str | None:
    """What the file really is, from its first bytes; None for anything we do not take."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"PK\x03\x04") and _is_docx(data):
        return "docx"
    return None


def clean_filename(name: str, kind: str) -> str:
    """A name safe to show and to save under: no folders, no hidden characters, and the extension of what the file really is."""
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(c for c in name if c.isprintable()).translate(str.maketrans('<>[]`"|:*?', "__________"))
    name = " ".join(name.split()).strip(". ")
    for extension in _EXTENSIONS[kind]:
        if name.lower().endswith(extension):
            name = name[: -len(extension)].strip(". ")
            break
    name = mask_abuse(mask_card_numbers(name[:80])).strip(". ") or "file"
    return f"{name}.{kind}"


def reply_text(support_email: str | None, *, unreadable: bool = False) -> str:
    """The fixed answer to an upload the assistant did not read. It holds nothing the customer typed."""
    start = (
        "Got your file, but I could not read it, so our team will check it. A clear photo often works better. "
        if unreadable
        else "Got your file. Our team can see it in this chat and will check it. I cannot read files myself. "
    )
    text = start + (
        "So that they can reach you, please send your name, your email or phone number, and your order number if you have one."
    )
    return f"{text} You can also email {support_email}." if support_email else text


def check_room(db: Session, project_id: uuid.UUID, session_id: uuid.UUID, size: int, support_email: str | None = None) -> None:
    """Refuse when this visitor, or this project, has sent as many files as it may."""
    since = datetime.now(timezone.utc) - timedelta(days=1)
    mine = ChatAttachment.project_id == project_id
    instead = f" Please email {support_email} instead." if support_email else ""

    def number(*where) -> int:
        return db.scalar(select(func.count()).select_from(ChatAttachment).where(mine, *where)) or 0

    if (limit := settings.limit_attachments_per_session_day) and number(ChatAttachment.session_id == session_id, ChatAttachment.created_at >= since) >= limit:
        raise AttachmentError(f"You have sent the most files allowed for today.{instead}", 429)
    full = AttachmentError(f"Files cannot be taken right now.{instead}", 429)
    if (limit := settings.limit_attachments_per_project_day) and number(ChatAttachment.created_at >= since) >= limit:
        logger.warning("file limit reached (scope=project-day, project=%s)", project_id)
        raise full
    if limit := settings.limit_attachment_bytes_per_project:
        kept = db.scalar(select(func.coalesce(func.sum(ChatAttachment.size_bytes), 0)).where(mine)) or 0
        if kept + size > limit:
            logger.warning("file limit reached (scope=project-space, project=%s)", project_id)
            raise full


@dataclass(frozen=True)
class Upload:
    """A file that passed the checks and is in the file store, not yet written into the chat."""

    id: uuid.UUID
    filename: str
    kind: str
    size_bytes: int
    key: str

    @property
    def content_type(self) -> str:
        return CONTENT_TYPES[self.kind]

    @property
    def message(self) -> str:
        return f"Attached file: {self.filename}"


def store_upload(
    db: Session, storage: FileStorage, *, project_id: uuid.UUID, session_id: uuid.UUID, filename: str, data: bytes, support_email: str | None
) -> Upload:
    """Check the file and put it in the file store. The caller must record it, or `discard` it."""
    if not data:
        raise AttachmentError("That file is empty.", 422)
    kind = detect_kind(data)
    if kind is None:
        raise AttachmentError(WRONG_TYPE, 415)
    check_room(db, project_id, session_id, len(data), support_email)
    db.commit()  # no connection is held while the file travels to the store
    attachment_id = uuid.uuid4()
    upload = Upload(attachment_id, clean_filename(filename, kind), kind, len(data), f"attachments/{storage.key_for(project_id, attachment_id, kind)}")
    storage.save(upload.key, data)
    return upload


def discard(storage: FileStorage, upload: Upload) -> None:
    """Nothing points at the file: do not leave it behind."""
    try:
        storage.delete(upload.key)
    except Exception:  # noqa: BLE001 - the first error matters more
        logger.error("could not remove an unused customer file: %s", upload.key)


def record_upload(
    db: Session, upload: Upload, *, project_id: uuid.UUID, session_id: uuid.UUID, message: Message, support_email: str | None
) -> None:
    """Write the file's details beside the message that announces it, in the caller's transaction."""
    lock_until_commit(db, f"attach:{project_id}")  # two uploads cannot both take the last place
    check_room(db, project_id, session_id, upload.size_bytes, support_email)
    db.add(
        ChatAttachment(
            id=upload.id,
            project_id=project_id,
            session_id=session_id,
            conversation_id=message.conversation_id,
            message_id=message.id,
            filename=upload.filename,
            content_type=upload.content_type,
            size_bytes=upload.size_bytes,
            storage_key=upload.key,
            stored_in=settings.knowledge_storage,
        )
    )


def save_for_the_team(
    db: Session,
    upload: Upload,
    *,
    project_id: uuid.UUID,
    session_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    support_email: str | None,
    unreadable: bool,
) -> tuple[uuid.UUID, Message, Message]:
    """The path without the AI: a message naming the file, a fixed reply, and a request for the team. Commits.

    Returns (conversation id, the customer's message, the reply). `conversation_id` must be the visitor's own, else LookupError.
    """
    if conversation_id is None:
        conversation = Conversation(project_id=project_id, session_id=session_id)
        db.add(conversation)
        db.flush()
        conversation_id = conversation.id
    else:
        touched = db.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id, Conversation.project_id == project_id, Conversation.session_id == session_id)
            .values(updated_at=func.now())
        )
        if touched.rowcount == 0:
            raise LookupError("not this visitor's conversation")
    user_row = Message(conversation_id=conversation_id, project_id=project_id, role="user", content=upload.message)
    db.add(user_row)
    db.flush()
    reply_row = Message(
        conversation_id=conversation_id, project_id=project_id, role="assistant", content=reply_text(support_email, unreadable=unreadable)
    )
    db.add(reply_row)
    record_upload(db, upload, project_id=project_id, session_id=session_id, message=user_row, support_email=support_email)
    waiting = db.scalar(
        select(SupportRequest.id)
        .where(SupportRequest.project_id == project_id, SupportRequest.conversation_id == conversation_id, SupportRequest.status == "open")
        .limit(1)
    )
    if waiting is None:  # one open request per chat is enough for the team to find it
        db.add(SupportRequest(project_id=project_id, session_id=session_id, conversation_id=conversation_id, reason=SUPPORT_REASON))
    db.commit()
    return conversation_id, user_row, reply_row
