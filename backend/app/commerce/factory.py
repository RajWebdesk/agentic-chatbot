"""Finds the store adapter for a project.

TEMPORARY (until Phase 4): every project uses a mock catalogue. In Phase 4 this looks up
the project's real store connection (for example Shopify) in the database instead.
"""

import uuid
from collections.abc import Sequence

from app.commerce.adapter import CommerceAdapter, StoreNotConnectedError
from app.commerce.mock_data import DEFAULT_CATALOGUE, RawProduct
from app.commerce.mock_store import MockCommerceAdapter
from app.models import DEFAULT_PROJECT_ID

# One catalogue per project. A project that is not listed has no store connected.
MOCK_CATALOGUES: dict[uuid.UUID, Sequence[RawProduct]] = {
    DEFAULT_PROJECT_ID: DEFAULT_CATALOGUE,
}


def get_commerce_adapter(project_id: uuid.UUID) -> CommerceAdapter:
    """Return the store adapter for THIS project only.

    `project_id` must come from the backend's trusted project resolution, never from the
    AI or from tool arguments.
    """
    catalogue = MOCK_CATALOGUES.get(project_id)
    if catalogue is None:
        raise StoreNotConnectedError("This project has no store connected.")
    return MockCommerceAdapter(catalogue)
