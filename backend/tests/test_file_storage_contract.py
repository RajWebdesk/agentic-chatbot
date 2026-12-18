"""Phase 10, step 4: every file-storage adapter (disk now, cloud later) must behave the same. A new adapter joins ADAPTERS."""

import uuid

import pytest

from app.knowledge.storage import FileStorage, InMemoryFileStorage, LocalFileStorage

P, D = uuid.uuid4(), uuid.uuid4()


@pytest.fixture(params=["local", "memory"])
def storage(request, tmp_path):
    return LocalFileStorage(tmp_path / "files") if request.param == "local" else InMemoryFileStorage()


def test_it_is_a_file_storage(storage):
    assert isinstance(storage, FileStorage)


def test_save_read_round_trip_and_overwrite(storage):
    key = storage.key_for(P, D, "pdf")
    storage.save(key, b"one")
    assert storage.read(key) == b"one"
    storage.save(key, b"two")
    assert storage.read(key) == b"two"


def test_a_missing_file_raises_file_not_found(storage):
    with pytest.raises(FileNotFoundError):
        storage.read(storage.key_for(P, uuid.uuid4(), "txt"))


def test_deleting_is_idempotent(storage):
    key = storage.key_for(P, D, "txt")
    storage.save(key, b"x")
    storage.delete(key)
    storage.delete(key)
    with pytest.raises(FileNotFoundError):
        storage.read(key)


@pytest.mark.parametrize("key", ["", "../x", "a/../../x", "/abs", "a//b", "a\\b", "c:x", "a/./b", "a\x00b"])
def test_unsafe_keys_are_refused(storage, key):
    for call in (lambda: storage.save(key, b"x"), lambda: storage.read(key), lambda: storage.delete(key)):
        with pytest.raises(ValueError):
            call()


@pytest.mark.parametrize("kind", ["PDF", "../pdf", "p.df", "", "p/df"])
def test_unsafe_file_kinds_are_refused(storage, kind):
    with pytest.raises(ValueError):
        storage.key_for(P, D, kind)


def test_keys_are_built_from_ids_only(storage):
    assert storage.key_for(P, D, "docx") == f"{P}/{D}.docx"


def test_two_projects_never_share_a_key(storage):
    other = uuid.uuid4()
    a, b = storage.key_for(P, D, "txt"), storage.key_for(other, D, "txt")
    storage.save(a, b"A")
    storage.save(b, b"B")
    assert storage.read(a) == b"A" and storage.read(b) == b"B"
