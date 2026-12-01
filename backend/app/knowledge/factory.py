"""Finds the knowledge base for a project.

TEMPORARY (until Phase 5): a small mock knowledge base per project. A project that has
none gets an EMPTY knowledge base, never another project's documents.
"""

import uuid
from collections.abc import Sequence

from app.knowledge.adapter import KnowledgeBase
from app.knowledge.mock_kb import DEFAULT_DOCUMENTS, KnowledgeDocument, MockKnowledgeBase
from app.models import DEFAULT_PROJECT_ID

MOCK_DOCUMENTS: dict[uuid.UUID, Sequence[KnowledgeDocument]] = {
    DEFAULT_PROJECT_ID: DEFAULT_DOCUMENTS,
}


def get_knowledge_base(project_id: uuid.UUID) -> KnowledgeBase:
    """Return the knowledge base for THIS project only (project comes from the backend)."""
    return MockKnowledgeBase(list(MOCK_DOCUMENTS.get(project_id, ())))
