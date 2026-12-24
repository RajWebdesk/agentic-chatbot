"""A small, careful client for BigCommerce's REST API (Phase 9, task 9.3; D-085).

The same safety rules as the Shopify client:
  * the request address is built ONLY from the validated store hash and fixed paths: the caller passes a path made by our own
    code, and ids in it are digits or a UUID that our code checked;
  * redirects are never followed, so the token can never be sent to another address;
  * every call has time limits and the answer size is capped while it is read;
  * the token travels only in the `X-Auth-Token` header and is never logged, never in an error and hidden from repr;
  * failures become our own error types with fixed, safe messages (BigCommerce's own error text is never logged or shown).

One API account (one token) is used for the catalogue, orders and carts, so the merchant should grant exactly: Products
read-only, Orders read-only, Carts modify, Information and settings read-only.
"""

import json
import logging
import time
from typing import Any

import httpx2

from app.commerce.adapter import StoreAuthenticationError, StoreUnavailableError
from app.commerce.shopify.client import shared_http_client
from app.config import settings
from app.stores.connections import StoreCredentials, normalise_shop_domain

logger = logging.getLogger(__name__)

API_BASE = "https://api.bigcommerce.com/stores"
_RETRY_STATUSES = frozenset({429, 502, 503, 504})
_MAX_RETRY_WAIT_SECONDS = 2.0


class BigCommerceClient:
    def __init__(self, credentials: StoreCredentials, *, http_client: httpx2.Client | None = None, sleep=time.sleep) -> None:
        if credentials.platform != "bigcommerce":
            raise StoreUnavailableError("These credentials are not for a BigCommerce store.")
        self._hash = normalise_shop_domain("bigcommerce", credentials.shop_domain)  # checked again: it becomes a URL
        self._token = credentials.token
        self._base = f"{API_BASE}/{self._hash}/"
        self._http = http_client or shared_http_client()
        self._sleep = sleep

    def __repr__(self) -> str:  # never show the token
        return f"{type(self).__name__}(store={self._hash!r})"

    @property
    def store_hash(self) -> str:
        return self._hash

    def request(
        self, method: str, path: str, *, params: dict[str, Any] | None = None, body: Any = None
    ) -> tuple[int, Any]:
        """One call. Returns (status, parsed JSON or None). 404 and the 4xx a cart change can earn (400, 409, 422) are
        returned for the caller to decide; a rejected token and trouble on the store's side raise."""
        headers = {"X-Auth-Token": self._token, "Accept": "application/json"}
        payload = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            payload = json.dumps(body).encode("utf-8")
        url = self._base + path.lstrip("/")
        for attempt in (1, 2):
            status, raw, wait = self._send(method, url, headers, payload, params)
            if status in _RETRY_STATUSES and attempt == 1 and method == "GET":  # a change is never sent twice
                delay = min(wait if wait is not None else 0.5, _MAX_RETRY_WAIT_SECONDS)
                logger.warning("BigCommerce answered %s; retrying once after %.1fs", status, delay)
                self._sleep(delay)
                continue
            break
        if status in (401, 403):
            logger.error("BigCommerce rejected our credentials (status %s, store %s)", status, self._hash)
            raise StoreAuthenticationError("The store connection was rejected. It may need to be reconnected.")
        if status in _RETRY_STATUSES:
            raise StoreUnavailableError("The store is busy right now.")
        if 300 <= status < 400:
            logger.error("BigCommerce answered with a redirect (status %s); refused", status)
            raise StoreUnavailableError("The store answered unexpectedly.")
        if status >= 500:
            logger.error("BigCommerce returned an error (status %s)", status)
            raise StoreUnavailableError("The store returned an error.")
        if status == 204 or not raw:
            return status, None
        try:
            return status, json.loads(raw)
        except ValueError as exc:
            logger.error("BigCommerce returned something that is not JSON (status %s)", status)
            raise StoreUnavailableError("The store returned an unreadable answer.") from exc

    def _send(self, method, url, headers, payload, params) -> tuple[int, bytes, float | None]:
        timeout = httpx2.Timeout(
            connect=settings.shopify_connect_timeout_seconds, read=settings.shopify_read_timeout_seconds, write=5.0, pool=2.0
        )
        limit = settings.shopify_max_response_bytes
        try:
            deadline = time.monotonic() + settings.store_total_timeout_seconds
            with self._http.stream(
                method, url, params=params, content=payload, headers=headers, timeout=timeout, follow_redirects=False
            ) as response:
                received = bytearray()
                for chunk in response.iter_bytes():
                    if time.monotonic() > deadline:
                        raise StoreUnavailableError("The store did not answer in time.")
                    received += chunk
                    if len(received) > limit:
                        raise StoreUnavailableError("The store's answer was too large.")
                wait = response.headers.get("x-rate-limit-time-reset-ms")
                try:
                    seconds = max(0.0, float(wait) / 1000) if wait is not None else None
                except ValueError:
                    seconds = None
                return response.status_code, bytes(received), seconds
        except httpx2.TimeoutException as exc:
            raise StoreUnavailableError("The store did not answer in time.") from exc
        except httpx2.TransportError as exc:
            logger.warning("Could not reach BigCommerce (%s)", type(exc).__name__)
            raise StoreUnavailableError("The store could not be reached.") from exc

    def get(self, path: str, **params: Any) -> tuple[int, Any]:
        return self.request("GET", path, params={k: v for k, v in params.items() if v is not None} or None)
