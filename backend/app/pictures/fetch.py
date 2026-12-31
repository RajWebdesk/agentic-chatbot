"""Downloading one product picture from Shopify's picture server, carefully.

The address comes from the store's own answer, but it is still checked: only https on cdn.shopify.com, no redirects, a size
limit while reading, and the bytes must really be a picture.
"""

import base64
import time
from http.cookiejar import CookieJar, DefaultCookiePolicy
from urllib.parse import urlsplit

import httpx2

from app.config import settings

ALLOWED_HOST = "cdn.shopify.com"
_TOTAL_SECONDS = 15.0


class PictureUnusable(Exception):
    """This address will never give a usable picture."""


class PictureUnavailable(Exception):
    """The picture could not be fetched right now; try again later."""


def allowed_address(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return parts.scheme == "https" and parts.netloc.lower() == ALLOWED_HOST
    except ValueError:
        return False


def picture_type(data: bytes) -> str | None:
    """The picture's kind, decided from its first bytes (never from what the server says)."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


_client: httpx2.Client | None = None


def _shared_client() -> httpx2.Client:
    global _client
    if _client is None:
        _client = httpx2.Client(follow_redirects=False, cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])))
    return _client


def fetch_picture(url: str, *, client: httpx2.Client | None = None) -> str:
    """The picture as a data URL (what the AI is sent)."""
    if not allowed_address(url):
        raise PictureUnusable("not a Shopify picture address")
    limit = settings.picture_max_bytes
    received = bytearray()
    deadline = time.monotonic() + _TOTAL_SECONDS
    try:
        with (client or _shared_client()).stream("GET", url, timeout=10.0, follow_redirects=False) as response:
            if response.status_code != 200:
                if response.status_code == 429 or response.status_code >= 500:
                    raise PictureUnavailable(f"status {response.status_code}")
                raise PictureUnusable(f"status {response.status_code}")
            for chunk in response.iter_bytes():
                received += chunk
                if len(received) > limit:
                    raise PictureUnusable("the picture is too large")
                if time.monotonic() > deadline:
                    raise PictureUnavailable("too slow")
    except (httpx2.TimeoutException, httpx2.TransportError) as error:
        raise PictureUnavailable(type(error).__name__) from error
    kind = picture_type(bytes(received))
    if kind is None:
        raise PictureUnusable("not a picture")
    return f"data:{kind};base64,{base64.b64encode(bytes(received)).decode('ascii')}"
