"""Where original uploaded files are kept (Phase 5, decisions D-057 and D-097).

A tiny interface (`save`, `read`, `delete`) with two real adapters, a folder and an S3-compatible bucket, so the place can change
by a setting without touching the rest of the code.

Safety: the storage key is built only from two UUIDs and a file type we control, never from the
uploader's file name, and every path is checked to stay inside the storage folder.
"""

import uuid
from pathlib import Path
from typing import Protocol, runtime_checkable

from app.config import Settings

STORAGE_TIMEOUT_SECONDS = 20
_s3_clients: dict[tuple[str, str, str], object] = {}  # one connection pool per store (a storage object is made per request)


def s3_client(endpoint_url: str, region: str, access_key_id: str, secret_access_key: str):
    """A boto3 client for an S3-compatible store: path-style addresses (the only kind Neon accepts), short timeouts."""
    cache_key = (endpoint_url, region, access_key_id)
    if cache_key not in _s3_clients:
        import boto3  # loaded only when a bucket is used
        from botocore.config import Config

        _s3_clients[cache_key] = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            region_name=region,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=5,
                read_timeout=STORAGE_TIMEOUT_SECONDS,
                retries={"max_attempts": 2, "mode": "standard"},
                # Amazon's newer extra checksums are not understood by every S3-compatible store.
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )
    return _s3_clients[cache_key]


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


class S3FileStorage:
    """A PRIVATE bucket in an S3-compatible store, reached from the server only. The bucket is made private when the owner
    creates it; nothing here ever hands out a link to a file."""

    def __init__(self, client, bucket: str) -> None:
        self._client = client
        self._bucket = bucket

    key_for = staticmethod(key_for)

    def _call(self, operation: str, key: str, **kwargs):
        from botocore.exceptions import BotoCoreError, ClientError

        key = check_key(key)
        try:
            return getattr(self._client, operation)(Bucket=self._bucket, Key=key, **kwargs)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in ("NoSuchKey", "404"):
                raise FileNotFoundError(key) from None
            raise StorageError(f"the file store refused the request ({code or 'unknown'})") from None
        except BotoCoreError as exc:
            raise StorageError(f"the file store could not be reached ({type(exc).__name__})") from None

    def save(self, key: str, data: bytes) -> None:
        self._call("put_object", key, Body=data, ContentType="application/octet-stream")

    def read(self, key: str) -> bytes:
        return self._call("get_object", key)["Body"].read()

    def delete(self, key: str) -> None:
        try:
            self._call("delete_object", key)
        except FileNotFoundError:
            pass  # already gone


def from_settings(settings: Settings) -> FileStorage:
    """The storage the settings choose."""
    if settings.knowledge_storage == "s3":
        key_id, secret = settings.s3_access_key_id, settings.s3_secret_access_key
        if not (settings.s3_endpoint_url and settings.s3_region and key_id and secret):
            raise StorageError("S3 storage needs S3_ENDPOINT_URL, S3_REGION, S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY.")
        client = s3_client(settings.s3_endpoint_url, settings.s3_region, key_id.get_secret_value(), secret.get_secret_value())
        return S3FileStorage(client, settings.knowledge_storage_bucket)
    return LocalFileStorage(settings.knowledge_storage_dir)
