"""A fake knowledge base for development and tests.

Everything here is invented. It stands in for the documents a business will upload in
Phase 5. Matching is simple word overlap, not meaning-based search.
"""

import re
from dataclasses import dataclass

from app.tools.schemas import KnowledgeSnippet

_STOPWORDS = frozenset(
    "a an the for in of to on is are do does can i my you your me we our it this that "
    "what how when where which who will be if or and with about any there have has get "
    "please tell much many long".split()
)


@dataclass(frozen=True)
class KnowledgeDocument:
    title: str
    text: str


def _words(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    stemmed = [t[:-1] if len(t) > 3 and t.endswith("s") else t for t in tokens]
    return {t for t in stemmed if t not in _STOPWORDS}


class MockKnowledgeBase:
    def __init__(self, documents: list[KnowledgeDocument]) -> None:
        self._documents = list(documents)

    def search(self, question: str, limit: int = 3, min_similarity: float | None = None) -> list[KnowledgeSnippet]:
        # `min_similarity` is accepted for the shared contract; word matching has no similarity score.
        wanted = _words(question)
        scored = []
        for document in self._documents:
            overlap = len(wanted & (_words(document.title) | _words(document.text)))
            title_hits = len(wanted & _words(document.title))
            if overlap:
                scored.append((overlap + 2 * title_hits, document))
        scored.sort(key=lambda item: (-item[0], item[1].title))
        return [
            KnowledgeSnippet(source_title=d.title, text=d.text) for _, d in scored[:limit]
        ]


DEFAULT_DOCUMENTS: tuple[KnowledgeDocument, ...] = (
    KnowledgeDocument(
        "Return and exchange policy",
        "Unused items in original packaging can be returned or exchanged within 15 days of "
        "delivery. Footwear must be unworn, with the box and tags intact. Innerwear, socks "
        "and personalised items cannot be returned. Exchanges depend on stock availability.",
    ),
    KnowledgeDocument(
        "Refund policy",
        "Approved returns are refunded to the original payment method within 5 to 7 working "
        "days after the item reaches our warehouse. Cash on delivery orders are refunded by "
        "bank transfer. Shipping charges are not refunded unless the item was faulty.",
    ),
    KnowledgeDocument(
        "Shipping and delivery",
        "Orders ship within 2 working days. Delivery usually takes 3 to 7 working days "
        "depending on location. Shipping is free on orders above Rs 999; otherwise a flat "
        "charge of Rs 60 applies. We currently deliver within India only.",
    ),
    KnowledgeDocument(
        "Payment methods",
        "We accept UPI, debit and credit cards, net banking and cash on delivery. Cash on "
        "delivery is available for orders up to Rs 5,000.",
    ),
    KnowledgeDocument(
        "Warranty",
        "Footwear carries a 3 month warranty against manufacturing defects. Damage from "
        "normal wear, water or misuse is not covered. Keep your invoice to make a claim.",
    ),
    KnowledgeDocument(
        "Contact and support hours",
        "Customer support is available Monday to Saturday, 10 am to 6 pm IST, by email at "
        "support@shop.example.test.",
    ),
)
