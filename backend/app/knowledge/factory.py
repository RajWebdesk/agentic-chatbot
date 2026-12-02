"""Finds the knowledge base for a project.

A project with uploaded documents is searched through them (Phase 5, `pgvector_kb.py`).

TEMPORARY (for a project with NO uploaded documents): the only documents are a small set of
INVENTED store policies (return window, support email...). They exist so the policy tool can be
built and tested, and they must never be presented as a real shop's facts:

  * outside development, every project gets an EMPTY knowledge base;
  * in development, a project with a real connected store also gets an EMPTY one (a real shop
    must not be told that its returns take 15 days because of a made-up document), and the
    assistant then honestly says it does not have that information;
  * only a development project with no real store sees the invented documents.

A project never receives another project's documents.
"""

import logging
import uuid
from collections.abc import Callable, Sequence

from app.config import settings
from app.knowledge.adapter import KnowledgeBase
from app.knowledge.embeddings import EmbeddingService, get_embedding_service
from app.knowledge.mock_kb import DEFAULT_DOCUMENTS, KnowledgeDocument, MockKnowledgeBase
from app.knowledge.pgvector_kb import PgVectorKnowledgeBase
from app.knowledge.service import project_has_documents
from app.models import DEFAULT_PROJECT_ID
from app.stores.connections import project_has_connected_store

logger = logging.getLogger(__name__)

MOCK_DOCUMENTS: dict[uuid.UUID, Sequence[KnowledgeDocument]] = {
    DEFAULT_PROJECT_ID: DEFAULT_DOCUMENTS,
}


def get_knowledge_base(
    project_id: uuid.UUID,
    *,
    store_checker: Callable[[uuid.UUID], bool] = project_has_connected_store,
    document_checker: Callable[[uuid.UUID], bool] = project_has_documents,
    embedder_factory: Callable[[], EmbeddingService] = get_embedding_service,
) -> KnowledgeBase:
    """Return the knowledge base for THIS project only (project comes from the backend).

    A project that has uploaded documents is answered from THEM, in every environment (that is
    the point of Phase 5). Only a project with none falls back to the temporary rules above.
    """
    if settings.knowledge_use_uploaded_documents and document_checker(project_id):
        return PgVectorKnowledgeBase(project_id, embedder_factory())
    if settings.environment != "development":
        return MockKnowledgeBase([])
    if settings.commerce_use_real_store and store_checker(project_id):
        logger.info("no knowledge documents for project %s: it has a real store and no uploaded documents yet", project_id)
        return MockKnowledgeBase([])
    return MockKnowledgeBase(list(MOCK_DOCUMENTS.get(project_id, ())))
