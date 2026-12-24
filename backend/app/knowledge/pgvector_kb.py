"""Meaning-based search over ONE project's uploaded documents (Phase 5, tasks 5.9 and 5.11).

How a question is answered: the question is embedded, then PostgreSQL finds the stored pieces
whose embeddings are closest (cosine distance). The search is filtered by `project_id` INSIDE
the database query, and the project comes from the backend (the AI cannot name one), so another
project's documents can never be returned.

Each result carries its source: the document's title and, when known, the heading the piece sat
under, so the assistant can say where an answer came from. Returned text is untrusted data to
quote, never instructions to follow.
"""

import logging
import uuid
from collections.abc import Callable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import rls
from app.config import settings
from app.db_types import vector_literal
from app.knowledge.embeddings import EmbeddingService
from app.models import EMBEDDING_DIMENSIONS
from app.tools.schemas import KnowledgeSnippet

logger = logging.getLogger(__name__)

_MAX_LIMIT = 20

# `<=>` is pgvector's cosine distance (0 = same direction, 2 = opposite); 1 - distance is the
# similarity. Only 'ready' documents are searched, and only pieces made with the SAME embedding model as the question:
# numbers from two models cannot be compared (after changing provider, documents must be uploaded again).
_SEARCH_SQL = text(
    """
    SELECT d.title AS title, c.heading AS heading, c.content AS content,
           1 - (c.embedding <=> CAST(:query AS vector)) AS similarity
    FROM knowledge_chunks c
    JOIN knowledge_documents d ON d.id = c.document_id AND d.project_id = c.project_id
    WHERE c.project_id = :project_id AND d.status = 'ready' AND c.embedding_model = :model
    ORDER BY c.embedding <=> CAST(:query AS vector), c.id
    LIMIT :limit
    """
)


def source_label(title: str, heading: str | None) -> str:
    """'Return Policy' or 'Return Policy > Footwear' for a source reference."""
    return f"{title} > {heading}" if heading and heading.lower() != title.lower() else title


class PgVectorKnowledgeBase:
    def __init__(
        self,
        project_id: uuid.UUID,
        embedder: EmbeddingService,
        session_factory: Callable[[], Session] | None = None,
        *,
        min_similarity: float | None = None,
    ) -> None:
        self._project_id = project_id
        self._embedder = embedder
        self._session_factory = session_factory
        self._min_similarity = settings.knowledge_min_similarity if min_similarity is None else min_similarity

    def search(
        self, question: str, limit: int | None = None, min_similarity: float | None = None
    ) -> list[KnowledgeSnippet]:
        """The most relevant pieces for a question, best first; empty if nothing is similar enough.

        `limit` and `min_similarity` override the defaults for this one search (a project's own settings).
        """
        from app.db import SessionLocal

        wanted = settings.knowledge_search_limit if limit is None else limit
        threshold = self._min_similarity if min_similarity is None else min_similarity
        count = min(max(wanted, 1), _MAX_LIMIT)
        query = vector_literal(self._embedder.embed_query(question), EMBEDDING_DIMENSIONS)
        with (self._session_factory or SessionLocal)() as db:
            rls.use(db, project_id=self._project_id)
            rows = db.execute(
                _SEARCH_SQL, {"query": query, "project_id": self._project_id, "limit": count, "model": self._embedder.model}
            ).all()
        snippets = [
            KnowledgeSnippet(source_title=source_label(row.title, row.heading), text=row.content)
            for row in rows
            if row.similarity >= threshold
        ]
        logger.info(
            "knowledge search (project=%s): %d of %d pieces were similar enough (best %.2f, cut-off %.2f)",
            self._project_id, len(snippets), len(rows), rows[0].similarity if rows else 0.0, threshold,
        )
        return snippets
