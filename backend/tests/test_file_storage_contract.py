"""Phase 10, step 4: every file-storage adapter (disk now, cloud later) must behave the same. A new adapter joins ADAPTERS."""

import uuid

import pytest

import io

from botocore.exceptions import ClientError, EndpointConnectionError

from app.knowledge.storage import (
    FileStorage,
    InMemoryFileStorage,
    LocalFileStorage,
    S3FileStorage,
    StorageError,
    from_settings,
    s3_client,
)

SECRET = "nsk_live_test_only"


class FakeS3:
    """The three S3 calls the adapter makes, failing the way the real ones do."""

    def __init__(self) -> None:
        self.files: dict[tuple[str, str], bytes] = {}

    def put_object(self, Bucket, Key, Body, ContentType):
        self.files[Bucket, Key] = Body

    def get_object(self, Bucket, Key):
        if (Bucket, Key) not in self.files:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        return {"Body": io.BytesIO(self.files[Bucket, Key])}

    def delete_object(self, Bucket, Key):
        self.files.pop((Bucket, Key), None)


P, D = uuid.uuid4(), uuid.uuid4()


@pytest.fixture(params=["local", "memory", "s3"])
def storage(request, tmp_path):
    if request.param == "s3":
        return S3FileStorage(FakeS3(), "knowledge")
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


def test_the_s3_client_uses_path_style_addresses_and_signs_with_the_key():
    from botocore.awsrequest import AWSResponse

    seen = []

    class Empty:
        def stream(self):
            yield b""

    def capture(request, **_):
        seen.append(request)
        return AWSResponse(request.url, 200, {}, Empty())

    client = s3_client("https://br-test.storage.example.test", "us-east-2", "nak_live_test", SECRET)
    client.meta.events.register("before-send.s3", capture)
    try:
        S3FileStorage(client, "knowledge").save(f"{P}/{D}.pdf", b"x")
    finally:
        client.meta.events.unregister("before-send.s3", capture)
    assert seen[0].method == "PUT"
    assert seen[0].url == f"https://br-test.storage.example.test/knowledge/{P}/{D}.pdf"
    authorization = seen[0].headers["Authorization"].decode()
    assert authorization.startswith("AWS4-HMAC-SHA256 Credential=nak_live_test/") and SECRET not in authorization


def test_a_store_failure_is_a_storage_error_without_the_key_or_the_reply():
    class Broken(FakeS3):
        def __init__(self, error):
            super().__init__()
            self.error = error

        def _fail(self, **_):
            raise self.error

        put_object = get_object = delete_object = lambda self, **kwargs: self._fail()

    refused = ClientError({"Error": {"Code": "AccessDenied", "Message": f"no {SECRET}"}}, "PutObject")
    down = EndpointConnectionError(endpoint_url=f"https://{SECRET}.example.test")
    for error in (refused, down):
        store = S3FileStorage(Broken(error), "knowledge")
        for call in (lambda: store.save("a/b.txt", b"x"), lambda: store.read("a/b.txt"), lambda: store.delete("a/b.txt")):
            with pytest.raises(StorageError) as caught:
                call()
            assert SECRET not in str(caught.value) and caught.value.__cause__ is None


def test_s3_storage_needs_all_its_settings():
    from app.config import Settings

    partial = Settings(_env_file=None, postgres_password="x", knowledge_storage="s3", s3_endpoint_url="https://s.example.test")
    with pytest.raises(StorageError):
        from_settings(partial)
