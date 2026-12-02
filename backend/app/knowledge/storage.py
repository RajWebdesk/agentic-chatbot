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
