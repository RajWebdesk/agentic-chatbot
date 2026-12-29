"""A small, careful client for Shopify's Storefront API (GraphQL over HTTPS).

Safety rules built in:
  * The request address is built ONLY from the validated shop domain and the validated API
    version. Nothing from the customer or the AI ever reaches the URL.
  * Redirects are never followed, so the private token can never be sent to another address.
  * Every call has connect and read time limits, and the response size is capped while it is
    being read, so a slow or huge answer cannot stall or flood the server.
  * The token is sent only in the request header. It is never logged, never put in an error
    message, and hidden from repr.
  * Failures become our own error types with fixed, safe messages. Shopify's error TEXT is
    not logged (it can echo customer search words); only status codes and error codes are.
"""

import json
import logging
import re
import time
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any

import httpx2

from app.commerce.adapter import StoreAuthenticationError, StoreUnavailableError
from app.config import settings
from app.stores.connections import StoreCredentials, normalise_shop_domain

logger = logging.getLogger(__name__)

_API_VERSION = re.compile(r"^\d{4}-\d{2}$")
_RETRY_STATUSES = frozenset({429, 502, 503, 504})
_MAX_RETRY_WAIT_SECONDS = 2.0

# One shared connection pool for all stores (thread-safe). Tests pass their own.
_shared_http_client: httpx2.Client | None = None


def shared_http_client() -> httpx2.Client:
    global _shared_http_client
    if _shared_http_client is None:
        _shared_http_client = httpx2.Client(
            limits=httpx2.Limits(max_connections=20, max_keepalive_connections=10),
            follow_redirects=False,
            # Every project's store goes through this one client, so a cookie one store sets is never kept or sent on.
            cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])),
        )
    return _shared_http_client


class ShopifyStorefrontClient:
    _API_PATH = "api"  # https://<shop>/api/<version>/graphql.json
    _TOKEN_HEADER = "Shopify-Storefront-Private-Token"
    _SENDS_BUYER_IP = True

    def __init__(
        self,
        credentials: StoreCredentials,
        *,
        api_version: str | None = None,
        http_client: httpx2.Client | None = None,
        sleep=time.sleep,
    ) -> None:
        if credentials.platform != "shopify":
            raise StoreUnavailableError("These credentials are not for a Shopify store.")
        version = api_version or settings.shopify_api_version
        if not _API_VERSION.fullmatch(version):
            raise StoreUnavailableError("The Shopify API version setting is invalid.")
        # Check again, even though it was checked when saved: it is about to become a URL.
        self._domain = normalise_shop_domain("shopify", credentials.shop_domain)
        self._token = credentials.token
        self._url = f"https://{self._domain}/{self._API_PATH}/{version}/graphql.json"
        self._http = http_client or shared_http_client()
        self._sleep = sleep
        # Shopify's own error text from the latest failed call. It is NEVER logged or shown to
        # the AI or customers (it can echo what a customer typed); only the developer check
        # script (scripts/check_store.py) prints it, using invented test searches.
        self.last_error_messages: list[str] = []

    def __repr__(self) -> str:  # never show the token
        return f"{type(self).__name__}(domain={self._domain!r})"

    @property
    def shop_domain(self) -> str:
        return self._domain

    def query(
        self,
        graphql: str,
        variables: dict[str, Any] | None = None,
        *,
        buyer_ip: str | None = None,
    ) -> dict[str, Any]:
        """Run one GraphQL query and return its `data`. Raises StoreUnavailableError (or
        StoreAuthenticationError) with a safe message on any failure."""
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            self._TOKEN_HEADER: self._token,
        }
        if buyer_ip and self._SENDS_BUYER_IP:  # Shopify wants the real buyer's address on server-side calls (Phase 8)
            headers["Shopify-Storefront-Buyer-IP"] = buyer_ip
        payload = json.dumps({"query": graphql, "variables": variables or {}}).encode("utf-8")

        for attempt in (1, 2):
            status, body, retry_after = self._post(payload, headers)
            # A change (mutation) is never sent twice: the store may have applied it before failing to answer.
            if status in _RETRY_STATUSES and attempt == 1 and not graphql.lstrip().startswith("mutation"):
                wait = min(retry_after if retry_after is not None else 0.5, _MAX_RETRY_WAIT_SECONDS)
                logger.warning("Shopify answered %s; retrying once after %.1fs", status, wait)
                self._sleep(wait)
                continue
            break

        if status in (401, 403):
            logger.error("Shopify rejected our credentials (status %s, shop %s)", status, self._domain)
            raise StoreAuthenticationError("The store connection was rejected. It may need to be reconnected.")
        if status in _RETRY_STATUSES:
            logger.warning("Shopify is busy or unavailable (status %s)", status)
            raise StoreUnavailableError("The store is busy right now.")
        if 300 <= status < 400:
            logger.error("Shopify answered with a redirect (status %s); refused", status)
            raise StoreUnavailableError("The store answered unexpectedly.")
        if status >= 400 and not body:
            logger.error("Shopify returned an error (status %s)", status)
            raise StoreUnavailableError("The store returned an error.")

        try:
            document = json.loads(body)
        except ValueError as exc:
            logger.error("Shopify returned something that is not JSON (status %s)", status)
            raise StoreUnavailableError("The store returned an unreadable answer.") from exc
        if not isinstance(document, dict):
            raise StoreUnavailableError("The store returned an unreadable answer.")

        errors = document.get("errors")
        data = document.get("data")
        self.last_error_messages = []
        if errors:
            self.last_error_messages = [
                str(e.get("message", ""))[:300] for e in errors if isinstance(e, dict)
            ][:5]
            codes = sorted(
                {str((e.get("extensions") or {}).get("code", "unknown")) for e in errors if isinstance(e, dict)}
            )
            # Codes only: Shopify's messages can repeat what the customer typed.
            logger.warning("Shopify reported errors (status %s, codes %s)", status, codes)
            if not isinstance(data, dict) or not data or any(value is None for value in data.values()):
                if "ACCESS_DENIED" in codes or "UNAUTHORIZED" in codes:
                    raise StoreAuthenticationError("The store connection was rejected. It may need to be reconnected.")
                raise StoreUnavailableError("The store could not answer that request.")
        if not isinstance(data, dict):
            raise StoreUnavailableError("The store returned an unreadable answer.")
        return data

    def _post(self, payload: bytes, headers: dict[str, str]) -> tuple[int, bytes, float | None]:
        """One HTTP attempt. Returns (status, body, Retry-After seconds)."""
        timeout = httpx2.Timeout(
            connect=settings.shopify_connect_timeout_seconds,
            read=settings.shopify_read_timeout_seconds,
            write=5.0,
            pool=2.0,
        )
        limit = settings.shopify_max_response_bytes
        try:
            deadline = time.monotonic() + settings.store_total_timeout_seconds
            with self._http.stream(
                "POST", self._url, content=payload, headers=headers, timeout=timeout, follow_redirects=False
            ) as response:
                received = bytearray()
                for chunk in response.iter_bytes():
                    if time.monotonic() > deadline:
                        logger.warning("Shopify answered too slowly (shop %s)", self._domain)
                        raise StoreUnavailableError("The store did not answer in time.")
                    received += chunk
                    if len(received) > limit:
                        logger.error("Shopify answer exceeded %d bytes; refused", limit)
                        raise StoreUnavailableError("The store's answer was too large.")
                retry_after = _parse_retry_after(response.headers.get("retry-after"))
                return response.status_code, bytes(received), retry_after
        except httpx2.TimeoutException as exc:
            logger.warning("Shopify request timed out (shop %s)", self._domain)
            raise StoreUnavailableError("The store did not answer in time.") from exc
        except httpx2.TransportError as exc:
            logger.warning("Could not reach Shopify (%s)", type(exc).__name__)
            raise StoreUnavailableError("The store could not be reached.") from exc


class ShopifyAdminClient(ShopifyStorefrontClient):
    """The same careful client, for the Admin API: used ONLY to read orders (Phase 9, D-085).

    A different address path and a different token header, nothing else. Its token can read orders, which is far more
    sensitive than the storefront token, so it is a separate credential, sealed under its own label, and this client is
    used only by the order lookup. It never sends a buyer address.
    """

    _API_PATH = "admin/api"
    _TOKEN_HEADER = "X-Shopify-Access-Token"
    _SENDS_BUYER_IP = False


def _parse_retry_after(value: str | None) -> float | None:
    try:
        return max(0.0, float(value)) if value is not None else None
    except ValueError:
        return None
