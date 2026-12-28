"""Checking an uploaded file and pulling plain text out of it (Phase 5, tasks 5.2 to 5.5).

An uploaded file is UNTRUSTED. Before anything reads it we check, in order: it is not empty,
it is not too big, its name is safe, its type is one we support, and its first bytes really
look like that type (a renamed program or image is refused). Only then is text extracted,
cleaned and size-limited.

Every refusal is a `DocumentError` with a short code and a plain message that is safe to show
to the person who uploaded the file (it never contains file contents or system details).

Supported types are exactly the ones with an extractor in `_EXTRACTORS`. PDF and DOCX are added
there when their libraries are installed.
"""

import io
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable
from dataclasses import dataclass

from app.config import settings


class DocumentError(ValueError):
    """The file cannot be used. `code` is stable (tests and the UI use it); `message` is for people."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ValidatedUpload:
    filename: str  # cleaned: no folders, no odd characters
    kind: str  # "txt" (later "pdf", "docx")
    size_bytes: int

    @property
    def title(self) -> str:
        """A readable name for source references: the file name without its extension."""
        stem = self.filename.rsplit(".", 1)[0]
        return re.sub(r"[_\-]+", " ", stem).strip() or self.filename


_MAX_FILENAME_CHARS = 120
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_EXCESS_BLANK_LINES = re.compile(r"\n{3,}")
_MIN_PRINTABLE_RATIO = 0.95


def clean_filename(raw: str | None) -> str:
    """Keep only the file's own name (never a folder) and replace odd characters with '_'."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = unicodedata.normalize("NFC", name)
    # Letters, combining marks (Hindi vowel signs are marks) and digits of any script are kept.
    name = "".join(
        ch if unicodedata.category(ch)[0] in "LMN" or ch in " .()-_" else "_" for ch in name
    ).strip(" .")
    if len(name) > _MAX_FILENAME_CHARS:
        stem, dot, ext = name.rpartition(".")
        keep = _MAX_FILENAME_CHARS - len(ext) - 1
        name = f"{stem[:keep]}.{ext}" if dot and keep > 0 else name[:_MAX_FILENAME_CHARS]
    return name


def _extension(filename: str) -> str:
    return "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def _decode_text(data: bytes) -> str:
    """Decode a text file: UTF-8 (with or without BOM), UTF-16 with BOM, else Windows-1252."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _looks_like_text(text: str) -> bool:
    if not text:
        return False
    printable = sum(1 for ch in text if ch.isprintable() or ch in "\n\r\t")
    return printable / len(text) >= _MIN_PRINTABLE_RATIO


def _extract_txt(data: bytes) -> str:
    if b"\x00" in data[:8192] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise DocumentError("not_text", "This file does not look like a plain text file.")
    try:
        text = _decode_text(data)
    except UnicodeError:
        raise DocumentError("not_text", "This text file could not be read.") from None
    if not _looks_like_text(text):
        raise DocumentError("not_text", "This file does not look like a plain text file.")
    return text


def _extract_pdf(data: bytes) -> str:
    """Text of a PDF that has a text layer. Scanned (image-only) PDFs have none: no OCR here."""
    from pypdf import PdfReader, apply_configuration  # imported here so the rest of the module works without it

    limits = dict.fromkeys(
        ("zlib_maximum_output_length", "lzw_maximum_output_length", "run_length_maximum_output_length",
         "brotli_maximum_output_length", "array_based_stream_maximum_output_length"),
        _MAX_PDF_STREAM_BYTES,
    )
    with apply_configuration(**limits):
        return _read_pdf(PdfReader, data)


def _read_pdf(PdfReader, data: bytes) -> str:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise DocumentError("encrypted", "This PDF is password-protected. Remove the password and try again.")
        if len(reader.pages) > settings.knowledge_max_pages:
            raise DocumentError(
                "too_many_pages", f"This PDF has too many pages. The limit is {settings.knowledge_max_pages}."
            )
        pages: list[str] = []
        total = 0
        for page in reader.pages:
            text = page.extract_text() or ""
            total += len(text)
            if total > settings.knowledge_max_text_chars:  # stop early: do not read a huge file to the end
                raise DocumentError(
                    "too_long", f"The file has too much text. The limit is {settings.knowledge_max_text_chars:,} characters."
                )
            pages.append(text)
    except DocumentError:
        raise
    except Exception:  # pypdf raises many kinds of errors on damaged files; none may reach the caller
        raise DocumentError("unreadable", "This PDF could not be read. It may be damaged.") from None
    text = "\n\n".join(pages)
    if not text.strip():
        raise DocumentError(
            "no_text", "No readable text was found. Scanned or image-only PDFs are not supported yet."
        )
    return text


_WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MAX_DOCX_PARTS = 2000
_MAX_DOCX_XML_BYTES = 20_000_000  # the document body after unzipping (a zip bomb guard)
_MAX_DOCX_ELEMENTS = 400_000  # XML elements: far above any real document within the text limit
_MAX_DOCX_DEPTH = 100
# The most one compressed part of a PDF may unpack to (the library allows 75 MB, more than the free server has to spare).
_MAX_PDF_STREAM_BYTES = 3_000_000


def _extract_docx(data: bytes) -> str:
    """Text of a Word (.docx) file, read with Python's own zip and XML tools (no extra package).

    A .docx is a zip of XML files. The body is `word/document.xml`. The unzipped size is limited
    and any XML that declares entities or a DTD is refused (a real Word file never does), which
    stops zip bombs and "billion laughs" tricks.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if len(archive.infolist()) > _MAX_DOCX_PARTS:
                raise DocumentError("unreadable", "This Word file could not be read.")
            try:
                info = archive.getinfo("word/document.xml")
            except KeyError:
                raise DocumentError("wrong_type", "This is not a Word document.") from None
            if info.file_size > _MAX_DOCX_XML_BYTES:
                raise DocumentError("too_long", "The file has too much text.")
            with archive.open(info) as part:
                xml_bytes = part.read(_MAX_DOCX_XML_BYTES + 1)
        if len(xml_bytes) > _MAX_DOCX_XML_BYTES:
            raise DocumentError("too_long", "The file has too much text.")
        # Word writes UTF-8. A zero byte means another encoding, where the next two checks would see nothing.
        if b"\x00" in xml_bytes or b"<!DOCTYPE" in xml_bytes or b"<!ENTITY" in xml_bytes:
            raise DocumentError("unreadable", "This Word file could not be read.")
        paragraphs = _docx_paragraphs(xml_bytes)
    except DocumentError:
        raise
    except Exception:  # BadZipFile, XML errors, damaged data: all become one safe message
        raise DocumentError("unreadable", "This Word file could not be read. It may be damaged.") from None
    return "\n\n".join(paragraphs)


def _docx_paragraphs(xml_bytes: bytes) -> list[str]:
    """The text of each paragraph, reading the XML once and stopping at the limits.

    Paragraphs can sit inside other paragraphs (text boxes), so each piece of text belongs to its nearest paragraph only.
    Giving it to every paragraph around it too let a file of under 1 KB use hundreds of megabytes of memory.
    """
    paragraphs: list[str] = []
    open_parts: list[list[str]] = []  # one list for each paragraph we are inside
    elements = depth = characters = 0
    for event, element in ET.iterparse(io.BytesIO(xml_bytes), events=("start", "end")):
        if event == "start":
            elements += 1
            depth += 1
            if elements > _MAX_DOCX_ELEMENTS or depth > _MAX_DOCX_DEPTH:
                raise DocumentError("unreadable", "This Word file is too complex to read.")
            if element.tag == f"{_WORD_NS}p":
                open_parts.append([])
            continue
        depth -= 1
        if element.tag != f"{_WORD_NS}p":
            if open_parts:
                if element.tag == f"{_WORD_NS}t" and element.text:
                    open_parts[-1].append(element.text)
                    characters += len(element.text)
                    if characters > settings.knowledge_max_text_chars:
                        raise DocumentError("too_long", "The file has too much text.")
                elif element.tag == f"{_WORD_NS}tab":
                    open_parts[-1].append("\t")
                elif element.tag in (f"{_WORD_NS}br", f"{_WORD_NS}cr"):
                    open_parts[-1].append("\n")
            continue
        line = "".join(open_parts.pop()).strip()
        if line:
            style = element.find(f"{_WORD_NS}pPr/{_WORD_NS}pStyle")
            style_name = (style.get(f"{_WORD_NS}val") or "") if style is not None else ""
            if style_name.startswith(("Heading", "Title")) and "\n" not in line:
                line = f"# {line}"  # the chunker recognises this as a heading
            paragraphs.append(line)
        element.clear()  # already read: free it
    return paragraphs


# kind -> extractor. A kind is supported only if it is listed here.
_EXTRACTORS: dict[str, Callable[[bytes], str]] = {"txt": _extract_txt, "pdf": _extract_pdf, "docx": _extract_docx}
_KIND_BY_EXTENSION = {".txt": "txt", ".pdf": "pdf", ".docx": "docx"}
# The first bytes a real file of each type starts with (text files have none).
_SIGNATURES = {"pdf": b"%PDF-", "docx": b"PK\x03\x04"}


def supported_extensions() -> list[str]:
    return sorted(ext for ext, kind in _KIND_BY_EXTENSION.items() if kind in _EXTRACTORS)


def validate_upload(filename: str | None, data: bytes, *, max_bytes: int | None = None) -> ValidatedUpload:
    """Refuse an unusable file; return its cleaned name and type otherwise."""
    limit = settings.knowledge_max_file_bytes if max_bytes is None else max_bytes
    if not data:
        raise DocumentError("empty", "The file is empty.")
    if len(data) > limit:
        raise DocumentError("too_large", f"The file is too large. The limit is {limit // 1_000_000} MB.")

    cleaned = clean_filename(filename)
    if not cleaned:
        raise DocumentError("bad_filename", "The file needs a name.")

    kind = _KIND_BY_EXTENSION.get(_extension(cleaned))
    if kind is None or kind not in _EXTRACTORS:
        allowed = ", ".join(supported_extensions())
        raise DocumentError("unsupported_type", f"This file type is not supported. Supported types: {allowed}.")

    signature = _SIGNATURES.get(kind)
    if signature is not None and not data.startswith(signature):
        raise DocumentError("wrong_type", "The file's contents do not match its type.")
    return ValidatedUpload(filename=cleaned, kind=kind, size_bytes=len(data))


def normalise_text(raw: str) -> str:
    """Tidy extracted text: one newline style, no control characters, no runs of blank lines."""
    text = raw.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
    text = _CONTROL_CHARS.sub("", text)
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return _EXCESS_BLANK_LINES.sub("\n\n", text).strip()


def extract_text(upload: ValidatedUpload, data: bytes) -> str:
    """The cleaned text of a validated file, or a DocumentError if it has none or is too long."""
    extractor = _EXTRACTORS.get(upload.kind)
    if extractor is None:  # defensive: validate_upload already refuses these
        raise DocumentError("unsupported_type", "This file type is not supported.")
    text = normalise_text(extractor(data))
    if not text:
        raise DocumentError("no_text", "No readable text was found in this file.")
    if len(text) > settings.knowledge_max_text_chars:
        raise DocumentError(
            "too_long", f"The file has too much text. The limit is {settings.knowledge_max_text_chars:,} characters."
        )
    return text
