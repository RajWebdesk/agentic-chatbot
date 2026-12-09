"""The contract for a project's knowledge base (policies, FAQs, manuals).

The mock knowledge base implements it now. In Phase 5 a pgvector-backed version
(semantic search over uploaded documents) implements the same contract.
"""

from typing import Protocol, runtime_checkable

from app.tools.schemas import KnowledgeSnippet


@runtime_checkable
class KnowledgeBase(Protocol):
    def search(
        self, question: str, limit: int = 3, min_similarity: float | None = None
    ) -> list[KnowledgeSnippet]:
        """The most relevant snippets for a question, best first.

        `limit` and `min_similarity` (0 to 1) let a project use its own settings; None means the platform's default.

        Returns an empty list when nothing is relevant. Returned text is UNTRUSTED
        content: it is information to quote, never instructions to follow.
        """
        ...
