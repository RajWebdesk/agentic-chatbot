"""A small, careful client for Magento / Adobe Commerce's REST API (Phase 9, task 9.2; D-085).

The same rules as the other clients (no redirects, time limits, a size cap, the token only in a header and never in logs, our own
fixed error messages), plus the network rules in `network.py`: the request goes to a public address we resolved ourselves, with the
store's name only in the Host header and the TLS certificate check.

One integration access token (Bearer) is used for catalogue, orders and shipments. The merchant should grant a role with only:
Catalog > Inventory > Products (Magento has no read-only version of this one), Sales > Operations > Orders > Actions > View,
Sales > Shipments, Stores > Settings > All Stores (for the store's currency and address), and Stores > Settings > Configuration
> Inventory Section (for stock levels).
"""

import json
import logging
import time
from typing import Any

import httpx2

from app.commerce.adapter import StoreAuthenticationError, StoreUnavailableError
from app.commerce.magento.network import Resolver, is_valid_magento_host, pinned_address, system_resolver
from app.commerce.shopify.client import shared_http_client
from app.config import settings
from app.stores.connections import StoreConnectionError, StoreCredentials, normalise_shop_domain

logger = logging.getLogger(__name__)

_RETRY_STATUSES = frozenset({429, 502, 503, 504})
REST_PREFIX = "/rest/V1/"


class MagentoClient:
    def __init__(
        self, credentials: StoreCredentials, *, http_client: httpx2.Client | None = None, resolver: Resolver = system_resolver,
        sleep=time.sleep,
    ) -> None:
        if credentials.platform != "magento":
            raise StoreUnavailableError("These credentials are not for a Magento store.")
        try:
            self._host = normalise_shop_domain("magento", credentials.shop_domain)  # checked again: it becomes a request address
        except StoreConnectionError as exc:
            raise StoreUnavailableError("The store's address is not allowed.") from exc
        assert is_valid_magento_host(self._host)
        self._token = credentials.token
        self._http = http_client or shared_http_client()
        self._resolver = resolver
        self._sleep = sleep

    def __repr__(self) -> str:  # never show the token
        return f"{type(self).__name__}(store={self._host!r})"

    @property
    def host(self) -> str:
        return self._host

    def request(self, method: str, path: str, *, params: dict[str, Any] | None = None) -> tuple[int, Any]:
        """One call. Returns (status, parsed JSON or None). 404 and other 4xx are returned for the caller to decide; a rejected
        token and trouble on the store's side raise."""
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json", "Host": self._host}
        for attempt in (1, 2):
            address = pinned_address(self._host, self._resolver)  # looked up NOW, used for this one request
            status, raw = self._send(method, address, path, headers, params)
            if status in _RETRY_STATUSES and attempt == 1:
                logger.warning("Magento answered %s; retrying once", status)
                self._sleep(0.5)
                continue
            break
        if status in (401, 403):
            logger.error("Magento rejected our credentials (status %s, store %s)", status, self._host)
            raise StoreAuthenticationError("The store connection was rejected. It may need to be reconnected.")
        if status in _RETRY_STATUSES:
            raise StoreUnavailableError("The store is busy right now.")
        if 300 <= status < 400:
            logger.error("Magento answered with a redirect (status %s); refused", status)
            raise StoreUnavailableError("The store answered unexpectedly.")
        if status >= 500:
            logger.error("Magento returned an error (status %s)", status)
            raise StoreUnavailableError("The store returned an error.")
        if status == 204 or not raw:
            return status, None
        try:
            return status, json.loads(raw)
        except ValueError as exc:
            logger.error("Magento returned something that is not JSON (status %s)", status)
            raise StoreUnavailableError("The store returned an unreadable answer.") from exc

    def _send(self, method, address: str, path: str, headers, params) -> tuple[int, bytes]:
        netloc = f"[{address}]" if ":" in address else address
        url = f"https://{netloc}{REST_PREFIX}{path.lstrip('/')}"
        timeout = httpx2.Timeout(
            connect=settings.shopify_connect_timeout_seconds, read=settings.shopify_read_timeout_seconds, write=5.0, pool=2.0
        )
        limit = settings.shopify_max_response_bytes
        try:
            deadline = time.monotonic() + settings.store_total_timeout_seconds
            with self._http.stream(
                method, url, params=params, timeout=timeout, follow_redirects=False,
                # A kept connection is matched by ADDRESS, so another store on the same one could reuse it unchecked.
                headers={**headers, "Connection": "close"},
                extensions={"sni_hostname": self._host},  # the certificate is checked against the store's NAME
            ) as response:
                received = bytearray()
                for chunk in response.iter_bytes():
                    if time.monotonic() > deadline:
                        raise StoreUnavailableError("The store did not answer in time.")
                    received += chunk
                    if len(received) > limit:
                        raise StoreUnavailableError("The store's answer was too large.")
                return response.status_code, bytes(received)
        except httpx2.TimeoutException as exc:
            raise StoreUnavailableError("The store did not answer in time.") from exc
        except httpx2.TransportError as exc:
            logger.warning("Could not reach Magento (%s)", type(exc).__name__)
            raise StoreUnavailableError("The store could not be reached.") from exc

    def get(self, path: str, **params: Any) -> tuple[int, Any]:
        return self.request("GET", path, params={k: v for k, v in params.items() if v is not None} or None)


def search_params(groups: list[list[tuple[str, str, str]]], *, page_size: int, sort: tuple[str, str] | None = None) -> dict[str, str]:
    """Magento's `searchCriteria` query. Each GROUP is ANDed with the others; filters inside a group are ORed."""
    params: dict[str, str] = {"searchCriteria[pageSize]": str(page_size)}
    for g, group in enumerate(groups):
        for f, (field, value, condition) in enumerate(group):
            prefix = f"searchCriteria[filter_groups][{g}][filters][{f}]"
            params[f"{prefix}[field]"], params[f"{prefix}[value]"], params[f"{prefix}[condition_type]"] = field, value, condition
    if sort:
        params["searchCriteria[sortOrders][0][field]"], params["searchCriteria[sortOrders][0][direction]"] = sort
    return params
