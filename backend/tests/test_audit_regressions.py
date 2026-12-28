"""Weaknesses found by the D-099 audit, so that they stay closed. No database, network or AI is used here."""

import io
import time
import uuid
import zipfile
import zlib
from types import SimpleNamespace

import httpx
import openai
import pytest

from app.agent.grounding import check_grounding
from app.ai.types import AIUnavailableError
from app.knowledge import embeddings
from app.knowledge.chunking import chunk_text
from app.knowledge.documents import DocumentError, extract_text, validate_upload
from app.knowledge.embeddings import OpenAICompatibleEmbeddingService
from app.models import EMBEDDING_DIMENSIONS
from app.moderation import MASK, mask_abuse
from app.privacy import CARD_REMOVED, mask_card_numbers

# --- text from a PDF: one line break per printed line, no blank lines ---

PDF_TEXT = """1. Shipping
We ship all over India and standard delivery takes four to seven days. Orders
above Rs 2000 ship free of charge to every city we serve in the country today.
2. Returns
You can return any unused item within thirty days of delivery, in its original
packaging with every tag. Sale items can only be exchanged and never refunded."""


def test_titles_in_pdf_text_start_their_own_piece():
    pieces = chunk_text(PDF_TEXT)
    assert [p.heading for p in pieces] == ["1. Shipping", "2. Returns"]
    assert "thirty days" not in pieces[0].text and "thirty days" in pieces[1].text


@pytest.mark.parametrize(
    "text",
    [
        "1.1 Create the repository\n1.2 Set up the frontend\n1.3 Set up the backend",
        "We accept these payment methods.\n● Cards\n● Net banking and every UPI application there is",
        "This sentence is long enough to have been wrapped by the printer at the edge.\nSo is this one, which carries on to the next line of the very same page\nand ends.",
    ],
)
def test_lists_and_wrapped_sentences_are_not_taken_for_titles(text):
    assert [p.heading for p in chunk_text(text)] == [None]


# --- a Word file built to use up the server's memory ---

_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _docx(body: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", f"<w:document {_W}><w:body>{body}</w:body></w:document>")
    return buffer.getvalue()


def _read(data: bytes) -> str:
    return extract_text(validate_upload("a.docx", data), data)


def test_deeply_nested_paragraphs_are_refused_quickly():
    data = _docx(("<w:p><w:r><w:t>" + "x" * 200 + "</w:t></w:r>") * 2000 + "</w:p>" * 2000)
    started = time.perf_counter()
    with pytest.raises(DocumentError) as caught:
        _read(data)
    assert caught.value.code == "unreadable" and time.perf_counter() - started < 2


def test_text_inside_a_text_box_is_read_once():
    data = _docx("<w:p><w:r><w:t>Outside.</w:t><w:drawing><w:p><w:r><w:t>Inside.</w:t></w:r></w:p></w:drawing></w:r></w:p>")
    assert _read(data) == "Inside.\n\nOutside."


def _pdf(repeats: int) -> bytes:
    """A valid one-page PDF whose compressed contents unpack to about 26 bytes times `repeats`."""
    packed = zlib.compress(b"BT /F1 12 Tf 72 720 Td " + b"(aaaaaaaaaaaaaaaaaaaa) Tj " * repeats + b"ET", 9)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(packed) + packed + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    table = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % table
    return bytes(out)


def test_a_pdf_that_unpacks_to_far_too_much_is_refused():
    small = _pdf(100)
    assert "aaaa" in extract_text(validate_upload("a.pdf", small), small)  # the file itself is sound
    bomb = _pdf(1_000_000)  # about 26 MB from a file of about 60 KB
    started = time.perf_counter()
    with pytest.raises(DocumentError):
        extract_text(validate_upload("a.pdf", bomb), bomb)
    assert time.perf_counter() - started < 5


# --- what the answer check accepts ---


@pytest.mark.parametrize(
    "answer",
    [
        "[Go to checkout](https://shop.example'@other.example/pay)",
        'Pay at https://shop.example"@other.example/pay',
        "[here](https://shop.example]@other.example)",
    ],
)
def test_a_link_cannot_hide_its_real_website_behind_the_stores_address(answer):
    assert [v.kind for v in check_grounding(answer, tool_results="", store_facts="https://shop.example")] == ["link"]


@pytest.mark.parametrize("answer", ["See https://shop.example.", 'Our site is "https://shop.example"', "**https://shop.example**"])
def test_the_stores_own_address_still_passes_with_punctuation(answer):
    assert check_grounding(answer, tool_results="", store_facts="https://shop.example") == []


@pytest.mark.parametrize("answer", ["It is ₹**1**.", "Price: ₹_1_ only"])
def test_a_price_in_bold_or_italics_is_still_checked(answer):
    assert [v.kind for v in check_grounding(answer, tool_results="")] == ["price"]


# --- messages ---


def test_a_message_built_to_stall_the_abuse_filter_is_quick():
    started = time.perf_counter()
    for message in ("bu" + "|" * 1998, "a" + "' " * 999, "s" + "$" * 1999):
        mask_abuse(message)
    assert time.perf_counter() - started < 1


def test_words_are_still_masked_around_a_long_run():
    assert mask_abuse("!!!!!!!!!! f.u.c.k !!!!!!!!!!") == f"!!!!!!!!!! {MASK} !!!!!!!!!!"
    assert mask_abuse("fuuuuuuuuuuck") == MASK


def test_a_card_number_written_with_dots_is_removed():
    assert mask_card_numbers("card 4111.1111.1111.1111 ok") == f"card {CARD_REMOVED} ok"


# --- the free key's limit of about 100 pieces a minute ---


def _rate_limit() -> openai.RateLimitError:
    request = httpx.Request("POST", "https://example.test/embeddings")
    return openai.RateLimitError("slow down", response=httpx.Response(429, request=request), body=None)


def _service(failures: int, waited: list[float]) -> OpenAICompatibleEmbeddingService:
    left = [failures]

    def create(**request):
        if left[0]:
            left[0] -= 1
            raise _rate_limit()
        return SimpleNamespace(data=[SimpleNamespace(index=i, embedding=[0.0] * EMBEDDING_DIMENSIONS) for i in range(len(request["input"]))])

    client = SimpleNamespace(embeddings=SimpleNamespace(create=create))
    return OpenAICompatibleEmbeddingService(api_key="k", model="m", timeout_seconds=5, client=client, sleep=waited.append)


def test_a_long_document_waits_for_the_next_minute():
    waited: list[float] = []
    assert len(_service(2, waited).embed_documents(["a"] * 120)) == 120
    assert len(waited) == 2


def test_the_waiting_is_bounded_and_a_question_does_not_wait():
    waited: list[float] = []
    with pytest.raises(AIUnavailableError):
        _service(1000, waited).embed_documents(["a"])
    assert len(waited) == embeddings._MAX_RATE_LIMIT_WAITS
    waited.clear()
    with pytest.raises(AIUnavailableError):
        _service(1, waited).embed_query("a")
    assert waited == []
