"""Phase 10, step 4: every file-storage adapter (disk now, cloud later) must behave the same. A new adapter joins ADAPTERS."""

import uuid

import pytest

import httpx2

from app.knowledge.storage import FileStorage, InMemoryFileStorage, LocalFileStorage, StorageError, SupabaseFileStorage

SECRET = "sb_secret_test_only"


def fake_supabase(files: dict[str, bytes], seen: list | None = None) -> httpx2.Client:
    """Stands in for Supabase Storage: the same paths, and a "not_found" body with status 400 for a missing file."""
    prefix = "/storage/v1/object/knowledge/"

    def handle(request: httpx2.Request) -> httpx2.Response:
        if seen is not None:
            seen.append(request)
        assert request.url.path.startswith(prefix)
        key = request.url.path[len(prefix):]
        if request.method == "POST":
            files[key] = request.content
            return httpx2.Response(200, json={"Key": key})
        if key not in files:
            return httpx2.Response(400, json={"statusCode": "404", "error": "not_found", "message": "Object not found"})
        if request.method == "DELETE":
            del files[key]
            return httpx2.Response(200, json={})
        return httpx2.Response(200, content=files[key])

    return httpx2.Client(transport=httpx2.MockTransport(handle))


def supabase(client: httpx2.Client) -> SupabaseFileStorage:
    return SupabaseFileStorage("https://abc.supabase.co/", SECRET, "knowledge", client=client)

P, D = uuid.uuid4(), uuid.uuid4()


@pytest.fixture(params=["local", "memory", "supabase"])
def storage(request, tmp_path):
    if request.param == "supabase":
        return supabase(fake_supabase({}))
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


def test_supabase_requests_carry_the_secret_key_and_overwrite():
    seen: list = []
    store = supabase(fake_supabase({}, seen))
    store.save(store.key_for(P, D, "pdf"), b"x")
    request = seen[0]
    assert str(request.url) == f"https://abc.supabase.co/storage/v1/object/knowledge/{P}/{D}.pdf"
    assert request.headers["apikey"] == SECRET and request.headers["authorization"] == f"Bearer {SECRET}"
    assert request.headers["x-upsert"] == "true"


def test_a_supabase_failure_is_a_storage_error_without_the_key_or_the_reply():
    def refuse(request):
        return httpx2.Response(403, text=f"denied {SECRET}")

    def down(request):
        raise httpx2.ConnectError(f"cannot reach {request.url} {SECRET}")

    for handler in (refuse, down):
        store = supabase(httpx2.Client(transport=httpx2.MockTransport(handler)))
        for call in (lambda: store.save("a/b.txt", b"x"), lambda: store.read("a/b.txt"), lambda: store.delete("a/b.txt")):
            with pytest.raises(StorageError) as error:
                call()
            assert SECRET not in str(error.value) and error.value.__cause__ is None


def test_supabase_storage_needs_its_address_and_key():
    for url, key in (("", SECRET), ("https://abc.supabase.co", "")):
        with pytest.raises(StorageError):
            SupabaseFileStorage(url, key, "knowledge")
