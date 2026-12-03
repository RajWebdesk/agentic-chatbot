"""Where original uploaded files are kept (Phase 5, decision D-057).

A tiny interface (`save`, `read`, `delete`) so Phase 10 can swap this folder for cloud storage
without touching the rest of the code.

Safety: the storage key is built only from two UUIDs and a file type we control, never from the
uploader's file name, and every path is checked to stay inside the storage folder.
"""

import uuid
from pathlib import Path


class LocalFileStorage:
    def __init__(self, root: Path) -> None:
        self._root = Path(root)

    @staticmethod
    def key_for(project_id: uuid.UUID, document_id: uuid.UUID, kind: str) -> str:
        if not kind.isalnum() or not kind.islower():
            raise ValueError("unsafe file kind")
        return f"{project_id}/{document_id}.{kind}"

    def _path(self, key: str) -> Path:
        # Refuse anything that is not a plain relative path made of safe parts, the same way on every
        # operating system (a backslash is a folder separator on Windows but an ordinary character on
        # Linux, so the check below alone would behave differently).
        parts = key.split("/")
        # (A colon is a drive letter or a hidden file stream on Windows; our keys never need one.)
        if not key or "\\" in key or ":" in key or "\x00" in key or any(part in ("", ".", "..") for part in parts):
            raise ValueError("storage key is not a plain relative path")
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
