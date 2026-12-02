"""Splitting a document's text into small searchable pieces (Phase 5, task 5.6).

Why small pieces: search finds the piece that matches a question, and only that piece (plus
a few others) is given to the AI. Pieces that are too big bury the answer; too small lose
context. The defaults (about 800 characters, 100 overlap) suit policies and FAQs.

How it splits, in order of preference: at blank lines (paragraphs), then at sentence ends, then
at spaces, and only as a last resort in the middle of a word. A heading line ("# Returns",
"SHIPPING", "Delivery times:") is kept together with the paragraph after it, and every piece
remembers the nearest heading above it so a source reference can say where it came from.
A new heading always starts a new piece, so a piece never mixes two sections. Inside a section,
each piece starts with the tail of the previous one (the overlap) so a sentence cut at a
boundary is still readable.

Pure text in, pieces out: no database, no AI, no files. The text is untrusted data; nothing
here interprets it.
"""

import re
from dataclasses import dataclass

from app.knowledge.documents import DocumentError

_SENTENCE_END = re.compile(r"(?<=[.!?।])\s+")  # । is the Hindi full stop
_BLOCK_SEPARATOR = "\n\n"
_MAX_HEADING_CHARS = 80


@dataclass(frozen=True)
class Chunk:
    index: int  # position in the document, from 0
    text: str
    heading: str | None  # nearest heading above this piece's own text, if any


def _is_heading(block: str) -> bool:
    """A short single line that looks like a title: '# Title', 'ALL CAPS', or 'Something:'."""
    if "\n" in block or len(block) > _MAX_HEADING_CHARS:
        return False
    if block.startswith("#"):
        return True
    letters = [c for c in block if c.isalpha()]
    if letters and block.endswith(":"):
        return True
    return len(letters) >= 3 and all(c.isupper() for c in letters) and not block.endswith((".", "!", "?"))


def _heading_text(block: str) -> str:
    return block.lstrip("#").strip().rstrip(":").strip()


def _hard_split(text: str, cap: int) -> list[str]:
    """Cut a very long run of text at spaces (or mid-word if it has none)."""
    pieces: list[str] = []
    rest = text.strip()
    while len(rest) > cap:
        cut = rest.rfind(" ", 0, cap + 1)
        if cut <= 0:
            cut = cap
        pieces.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        pieces.append(rest)
    return pieces


def _split_to_cap(text: str, cap: int) -> list[str]:
    """Break text into parts of at most `cap` characters, preferring sentence ends."""
    if len(text) <= cap:
        return [text]
    parts: list[str] = []
    current = ""
    for sentence in _SENTENCE_END.split(text):
        if len(sentence) > cap:
            if current:
                parts.append(current)
                current = ""
            parts.extend(_hard_split(sentence, cap))
        elif not current:
            current = sentence
        elif len(current) + 1 + len(sentence) <= cap:
            current = f"{current} {sentence}"
        else:
            parts.append(current)
            current = sentence
    if current:
        parts.append(current)
    return parts


def _tail(text: str, overlap: int) -> str:
    """The last `overlap` characters of a piece, starting at a word boundary."""
    if overlap <= 0 or not text:
        return ""
    tail = text[-overlap:]
    space = tail.find(" ")
    if 0 <= space < len(tail) - 1 and len(text) > overlap:
        tail = tail[space + 1 :]
    return tail.strip()


def chunk_text(
    text: str,
    *,
    max_chars: int = 800,
    overlap: int = 100,
    max_chunks: int | None = None,
) -> list[Chunk]:
    """Split `text` into pieces of at most `max_chars` characters (overlap included)."""
    if max_chars < 100:
        raise ValueError("max_chars must be at least 100")
    if not 0 <= overlap <= max_chars // 2:
        raise ValueError("overlap must be between 0 and half of max_chars")

    # Room is left in every piece for the overlap from the previous one and its separator.
    cap = max_chars - overlap - len(_BLOCK_SEPARATOR)

    # (text, heading in force, True if this piece starts a new section)
    pieces: list[tuple[str, str | None, bool]] = []
    heading: str | None = None
    previous_heading: str | None = None
    pending_heading_line: str | None = None
    for block in (b.strip() for b in re.split(r"\n\s*\n", text)):
        if not block:
            continue
        if _is_heading(block):
            if pending_heading_line is not None:  # two headings in a row: keep the first as text
                pieces.append((pending_heading_line, previous_heading, True))
            previous_heading = heading
            pending_heading_line = block
            heading = _heading_text(block) or heading
            continue
        starts_section = pending_heading_line is not None
        combined = f"{pending_heading_line}\n{block}" if starts_section else block
        pending_heading_line = None
        for number, part in enumerate(_split_to_cap(combined, cap)):
            pieces.append((part, heading, starts_section and number == 0))
    if pending_heading_line is not None:
        pieces.append((pending_heading_line, heading, True))

    chunks: list[Chunk] = []
    current = ""
    current_heading: str | None = None
    previous_text = ""

    def flush() -> None:
        nonlocal current, previous_text
        if current.strip():
            chunks.append(Chunk(index=len(chunks), text=current.strip(), heading=current_heading))
            previous_text = current
        current = ""

    for part, part_heading, starts_section in pieces:
        fits = current and len(current) + len(_BLOCK_SEPARATOR) + len(part) <= max_chars
        if fits and not starts_section:
            current = f"{current}{_BLOCK_SEPARATOR}{part}"
            continue
        flush()
        if max_chunks is not None and len(chunks) >= max_chunks:
            raise DocumentError("too_many_chunks", "This document is too long to be processed.")
        # A new section starts clean: text from the section above is not carried into it.
        carried = "" if starts_section else _tail(previous_text, overlap)
        current = f"{carried}{_BLOCK_SEPARATOR}{part}" if carried else part
        current_heading = part_heading
    flush()
    if max_chunks is not None and len(chunks) > max_chunks:
        raise DocumentError("too_many_chunks", "This document is too long to be processed.")
    return chunks
