"""Shared FastAPI dependencies."""

import uuid

from app.models import DEFAULT_PROJECT_ID


def get_current_project_id() -> uuid.UUID:
    """Tell the endpoint which project this request belongs to.

    TEMPORARY (until Phase 6): there is only one project, so this always returns the
    Default project. In Phase 6 this becomes the trusted project resolver (public widget
    ID + validated origin and session). Every query already filters by this value, so
    swapping in the real resolver changes only this function. The project must NEVER
    come from the request body or from the AI.
    """
    return DEFAULT_PROJECT_ID
