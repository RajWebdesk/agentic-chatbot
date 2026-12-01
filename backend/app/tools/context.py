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

    @classmethod
    def for_project(cls, project_id: uuid.UUID) -> "ToolContext":
        return cls(project_id=project_id, allowed_tools=get_allowed_tools(project_id))

    def commerce(self) -> CommerceAdapter:
        """This project's store (raises StoreNotConnectedError if it has none)."""
        return self.commerce_resolver(self.project_id)

    def knowledge(self) -> KnowledgeBase:
        """This project's knowledge base."""
        return self.knowledge_resolver(self.project_id)
