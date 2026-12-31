"""The trusted context every tool runs in.

The BACKEND builds this from its own project resolution and hands it to the tool. The AI
cannot see it, change it, or choose a different project: tools reach store data and
documents only through it.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from app.browser_cart import BrowserCart, CartOp
from app.carts import CartStore
from app.commerce.adapter import CommerceAdapter
from app.commerce.factory import get_commerce_adapter
from app.knowledge.adapter import KnowledgeBase
from app.knowledge.factory import get_knowledge_base
from app.actions import ActionService
from app.ai.base import AIService
from app.ai.factory import get_ai_service
from app.ai.types import TokenUsage
from app.pictures.fetch import fetch_picture
from app.support import SupportService
from app.order_verification import AttemptLog, VerifiedOrders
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
    # The visitor session making this request, set by the backend (never by the AI). Order tools need it to count tries.
    session_id: uuid.UUID | None = None
    order_attempts: AttemptLog = field(default_factory=AttemptLog, repr=False)
    # Which store cart belongs to this visitor session (Phase 9). The cart id never reaches the AI.
    carts: CartStore = field(default_factory=CartStore, repr=False)
    # Orders this visitor proved and the actions the assistant may PROPOSE (it has no way to confirm them).
    verified: VerifiedOrders = field(default_factory=VerifiedOrders, repr=False)
    actions: ActionService = field(default_factory=ActionService, repr=False)
    support: SupportService = field(default_factory=SupportService, repr=False)
    # The shopper's own cart as their browser showed it with this message (Shopify storefronts), and the operations the cart
    # tools queue for the widget to run on it. When `browser_cart` is set the cart tools use it instead of a server-side cart.
    browser_cart: BrowserCart | None = None
    cart_ops: list[CartOp] = field(default_factory=list, repr=False)
    # The project's saved support address, given to the customer along with a request for a person (D-098).
    support_email: str | None = None
    # Searching by how products look (app/pictures/search.py): the AI that matches pictures, the photo this customer sent
    # with this message (a data URL, with what was read from it), and what those AI calls used, counted with the reply.
    ai_resolver: Callable[[], AIService] = field(default=get_ai_service, repr=False)
    customer_photo: str | None = field(default=None, repr=False)
    customer_photo_text: str = field(default="", repr=False)
    ai_usage: list[TokenUsage | None] = field(default_factory=list, repr=False)
    picture_fetcher: Callable[[str], str] = field(default=fetch_picture, repr=False)
    session_factory: Callable | None = field(default=None, repr=False)  # None means the usual database sessions

    @classmethod
    def for_project(
        cls,
        project_id: uuid.UUID,
        *,
        allowed_tools: frozenset[str] | None = None,
        knowledge_limit: int | None = None,
        knowledge_min_similarity: float | None = None,
        session_id: uuid.UUID | None = None,
        browser_cart: BrowserCart | None = None,
        support_email: str | None = None,
        ai_resolver: Callable[[], AIService] = get_ai_service,
        customer_photo: str | None = None,
        customer_photo_text: str = "",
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
            session_id=session_id,
            browser_cart=browser_cart,
            support_email=support_email,
            ai_resolver=ai_resolver,
            customer_photo=customer_photo,
            customer_photo_text=customer_photo_text,
        )

    def commerce(self) -> CommerceAdapter:
        """This project's store (raises StoreNotConnectedError if it has none)."""
        return self.commerce_resolver(self.project_id)

    def knowledge(self) -> KnowledgeBase:
        """This project's knowledge base."""
        return self.knowledge_resolver(self.project_id)
