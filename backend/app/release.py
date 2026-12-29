"""Give the database connection back as soon as an endpoint has done its work.

FastAPI runs a normal (not `async`) endpoint in a worker thread, then needs ANOTHER worker thread to check the answer
before the request's session is closed. A connection still held at that point can deadlock a busy server: every thread is
waiting for a connection, and every connection is held by a request waiting for a thread. The load test showed exactly
that (30 second waits, then errors). So every route commits the request's session before it returns; the dependencies in
`app/deps.py` do the same.

Committing is safe here because it only happens when the endpoint SUCCEEDED: an endpoint that raises leaves the session
to be rolled back when it is closed. Loaded rows stay readable (`expire_on_commit=False`).
"""

import functools
import inspect
from collections.abc import Callable
from typing import Any

from fastapi.routing import APIRoute
from sqlalchemy.orm import Session


def releases_connection(endpoint: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(endpoint)
    def call(*args: Any, **kwargs: Any) -> Any:
        result = endpoint(*args, **kwargs)
        for value in kwargs.values():
            if isinstance(value, Session):
                value.commit()
        return result

    return call


class ReleasingRoute(APIRoute):
    """Use as `route_class` for every router."""

    def __init__(self, path: str, endpoint: Callable[..., Any], **kwargs: Any) -> None:
        if not inspect.iscoroutinefunction(endpoint) and not hasattr(endpoint, "__wrapped__"):
            endpoint = releases_connection(endpoint)  # once only: including a router builds the route again
        super().__init__(path, endpoint, **kwargs)
