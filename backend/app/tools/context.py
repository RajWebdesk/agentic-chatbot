"""The trusted context every tool runs in.

The BACKEND builds this from its own project resolution and hands it to the tool. The AI
cannot see it, change it, or choose a different project: tools reach store data and
documents only through it.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from app.commerce.adapter import CommerceAdapter
from app.commerce.factory import get_commerce_adapter
from app.knowledge.adapter import KnowledgeBase
from app.knowledge.factory import get_knowledge_base
from app.tools.permissions import get_allowed_tools


@dataclass(frozen=True)
class ToolContext:
    project_id: uuid.UUID
    allowed_tools: frozenset[str]
    # How to find this project's store and knowledge base. Tests can replace these.
    commerce_resolver: Callable[[uuid.UUID], CommerceAdapter] = field(
        default=get_commerce_adapter, repr=False
    )
    knowledge_resolver: Callable[[uuid.UUID], KnowledgeBase] = field(
        default=get_knowledge_base, repr=False
    )
    # This project's own knowledge search settings (Phase 6, task 6.3). None means the platform default.
    knowledge_limit: int | None = None
    knowledge_min_similarity: float | None = None

    @classmethod
    def for_project(
        cls,
        project_id: uuid.UUID,
        *,
        allowed_tools: frozenset[str] | None = None,
        knowledge_limit: int | None = None,
        knowledge_min_similarity: float | None = None,
    ) -> "ToolContext":
        """The context for a project the backend has resolved.

        Without `allowed_tools` the fixed permission table decides (a project not in it may use NO tool). The chat
        endpoint passes the tools of a resolved, active project; the AI never chooses any of these values.
        """
        return cls(
            project_id=project_id,
            allowed_tools=get_allowed_tools(project_id) if allowed_tools is None else allowed_tools,
            knowledge_limit=knowledge_limit,
            knowledge_min_similarity=knowledge_min_similarity,
        )

    def commerce(self) -> CommerceAdapter:
        """This project's store (raises StoreNotConnectedError if it has none)."""
        return self.commerce_resolver(self.project_id)

    def knowledge(self) -> KnowledgeBase:
        """This project's knowledge base."""
        return self.knowledge_resolver(self.project_id)
