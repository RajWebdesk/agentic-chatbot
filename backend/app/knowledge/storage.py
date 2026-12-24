"""Where original uploaded files are kept (Phase 5, decisions D-057 and D-096).

A tiny interface (`save`, `read`, `delete`) with two real adapters, a folder and Supabase Storage, so the place can change
by a setting without touching the rest of the code.

Safety: the storage key is built only from two UUIDs and a file type we control, never from the
uploader's file name, and every path is checked to stay inside the storage folder.
"""

import uuid
from pathlib import Path
from typing import Protocol, runtime_checkable

import httpx2

from app.config import Settings

STORAGE_TIMEOUT_SECONDS = 20.0
_shared_client: httpx2.Client | None = None


def _http_client() -> httpx2.Client:
    """One connection pool for all requests (a storage object is made per request)."""
    global _shared_client
    if _shared_client is None:
        _shared_client = httpx2.Client(timeout=STORAGE_TIMEOUT_SECONDS)
    return _shared_client


class StorageError(OSError):
    """The file store could not be reached or refused the request. The message never holds a key or a response body."""


def check_key(key: str) -> str:
    """Refuse anything that is not a plain relative path made of safe parts, the same way for every adapter and operating
    system (a backslash is a folder separator on Windows; a colon is a drive letter or a hidden file stream there)."""
    if not key or "\\" in key or ":" in key or "\x00" in key or any(part in ("", ".", "..") for part in key.split("/")):
        raise ValueError("storage key is not a plain relative path")
    return key


def key_for(project_id: uuid.UUID, document_id: uuid.UUID, kind: str) -> str:
    """The storage key of a document: two UUIDs and a file type we control, never the uploader's file name."""
    if not kind.isalnum() or not kind.islower():
        raise ValueError("unsafe file kind")
    return f"{project_id}/{document_id}.{kind}"


@runtime_checkable
class FileStorage(Protocol):
    """What the rest of the code needs from file storage (Phase 10, step 4). A cloud (object storage) adapter implements the same
    four methods; keys stay `<project>/<document>.<kind>` so files can be copied across unchanged."""

    def key_for(self, project_id: uuid.UUID, document_id: uuid.UUID, kind: str) -> str: ...
    def save(self, key: str, data: bytes) -> None: ...
    def read(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...


class InMemoryFileStorage:
    """Files kept in memory: for tests, and the reference for what any adapter must do (a missing key reads as FileNotFoundError,
    deleting a missing key is not an error, keys are checked the same way as on disk)."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    key_for = staticmethod(key_for)

    def save(self, key: str, data: bytes) -> None:
        self.files[check_key(key)] = bytes(data)

    def read(self, key: str) -> bytes:
        try:
            return self.files[check_key(key)]
        except KeyError:
            raise FileNotFoundError(key) from None

    def delete(self, key: str) -> None:
        self.files.pop(check_key(key), None)


class LocalFileStorage:
    def __init__(self, root: Path) -> None:
        self._root = Path(root)

    key_for = staticmethod(key_for)

    def _path(self, key: str) -> Path:
        check_key(key)
        root = self._root.resolve()
        path = (root / key).resolve()
        if root != path and root not in path.parents:
            raise ValueError("storage key points outside the storage folder")
        return path

    def save(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def read(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


class SupabaseFileStorage:
    """A PRIVATE bucket in Supabase Storage, reached with the secret key from the server only. The bucket is made private when
    the owner creates it; nothing here ever hands out a link to a file."""

    def __init__(self, url: str, secret_key: str, bucket: str, client: httpx2.Client | None = None) -> None:
        if not url or not secret_key:
            raise StorageError("Supabase Storage needs SUPABASE_URL and SUPABASE_SECRET_KEY.")
        self._base = f"{url.rstrip('/')}/storage/v1/object/{bucket}"
        self._headers = {"apikey": secret_key, "Authorization": f"Bearer {secret_key}"}
        self._client = client or _http_client()

    key_for = staticmethod(key_for)

    def _request(self, method: str, key: str, **kwargs) -> httpx2.Response:
        url = f"{self._base}/{check_key(key)}"
        headers = {**self._headers, **kwargs.pop("headers", {})}
        try:
            return self._client.request(method, url, headers=headers, **kwargs)
        except httpx2.HTTPError as exc:
            raise StorageError(f"the file store could not be reached ({type(exc).__name__})") from None

    @staticmethod
    def _is_missing(response: httpx2.Response) -> bool:
        """Storage answers 404, or (older) 400 with a "not_found" body, for a file that is not there."""
        if response.status_code == 404:
            return True
        if response.status_code != 400:
            return False
        try:
            body = response.json()
            return str(body.get("statusCode")) == "404" or body.get("error") == "not_found"
        except (ValueError, AttributeError):
            return False

    def save(self, key: str, data: bytes) -> None:
        headers = {"Content-Type": "application/octet-stream", "x-upsert": "true"}
        response = self._request("POST", key, content=data, headers=headers)
        if not response.is_success:
            raise StorageError(f"the file store refused to save (HTTP {response.status_code})")

    def read(self, key: str) -> bytes:
        response = self._request("GET", key)
        if self._is_missing(response):
            raise FileNotFoundError(key)
        if not response.is_success:
            raise StorageError(f"the file store refused to read (HTTP {response.status_code})")
        return response.content

    def delete(self, key: str) -> None:
        response = self._request("DELETE", key)
        if not response.is_success and not self._is_missing(response):
            raise StorageError(f"the file store refused to delete (HTTP {response.status_code})")


def from_settings(settings: Settings) -> FileStorage:
    """The storage the settings choose."""
    if settings.knowledge_storage == "supabase":
        secret = settings.supabase_secret_key.get_secret_value() if settings.supabase_secret_key else ""
        return SupabaseFileStorage(settings.supabase_url or "", secret, settings.knowledge_storage_bucket)
    return LocalFileStorage(settings.knowledge_storage_dir)
