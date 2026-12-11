"""Phase 5, task 5.1: the knowledge upload, list and delete endpoints (fake embeddings, rolled-back database)."""

import tempfile
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import engine, get_db
from app.members import grant_role
from app.ai.types import AIUnavailableError
from app.knowledge.embeddings import FakeEmbeddingService, get_embedding_service
from app.knowledge.storage import LocalFileStorage
from app.main import app
from app.models import DEFAULT_PROJECT_ID, KnowledgeChunk, KnowledgeDocument, Project
from app.routers.knowledge import get_storage

POLICY = b"# Returns\n\nItems can be returned within 15 days if unused.\n\n# Shipping\n\nWe ship in 3 to 5 working days."
ME = uuid.UUID("00000000-0000-4000-8000-0000000000bb")  # the signed-in development user: owner of the Default project
URL = f"/api/projects/{DEFAULT_PROJECT_ID}/knowledge/documents"
OCTET = {"Content-Type": "application/octet-stream"}


@pytest.fixture
def db() -> Iterator[Session]:
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    # Your development database may hold real uploaded documents. Inside this test's own
    # transaction (rolled back at the end, so nothing is really deleted) start from a clean
    # slate: the pieces go with their documents.
    # (committed into the test's savepoint, so a rollback inside the code under test cannot bring
    # the real documents back)
    session.execute(delete(KnowledgeDocument))
    grant_role(session, DEFAULT_PROJECT_ID, ME, "owner")
    session.commit()
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()


@pytest.fixture
def folder() -> Iterator[Path]:
    with tempfile.TemporaryDirectory() as path:
        yield Path(path)


@pytest.fixture
def client(db, folder) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_embedding_service] = lambda: FakeEmbeddingService()
    app.dependency_overrides[get_storage] = lambda: LocalFileStorage(folder)
    try:
        yield TestClient(app, headers={"X-Dev-User-Id": str(ME)})
    finally:
        app.dependency_overrides.clear()


def upload(client, name="policy.txt", data=POLICY):
    return client.post(f"{URL}?filename={name}", content=data, headers=OCTET)


def count(db, model) -> int:
    return db.scalar(select(func.count()).select_from(model))


def test_a_document_can_be_uploaded_listed_and_deleted(client, db):
    response = upload(client)
    assert response.status_code == 201
    body = response.json()
    assert (body["title"], body["kind"], body["status"], body["chunk_count"]) == ("policy", "txt", "ready", 2)
    assert body["size_bytes"] == len(POLICY)

    listed = client.get(URL).json()["documents"]
    assert [d["id"] for d in listed] == [body["id"]]

    assert client.delete(f"{URL}/{body['id']}").status_code == 204
    assert client.get(URL).json() == {"documents": []}
    assert count(db, KnowledgeChunk) == 0


def test_the_response_never_shows_paths_hashes_or_the_project(client):
    body = upload(client).json()
    assert set(body) == {"id", "filename", "title", "kind", "size_bytes", "status", "chunk_count", "created_at"}


def test_the_same_file_twice_is_a_conflict(client):
    assert upload(client).status_code == 201
    again = upload(client, name="other name.txt")
    assert again.status_code == 409 and "already" in again.json()["detail"]


@pytest.mark.parametrize(
    "name, data, status",
    [
        ("run.exe", b"MZ\x90\x00", 415),
        ("notes", b"hello", 415),
        ("empty.txt", b"", 422),
        ("fake.pdf", b"just text", 422),
        ("blank.txt", b"   \n\n  ", 422),
        ("binary.txt", b"\x00\x01\x02binary\x00" * 50, 422),
    ],
)
def test_unusable_files_get_a_clear_status_and_save_nothing(client, db, name, data, status):
    before = count(db, KnowledgeDocument)
    response = upload(client, name, data)
    assert response.status_code == status and isinstance(response.json()["detail"], str)
    assert count(db, KnowledgeDocument) == before


def test_a_file_over_the_limit_is_refused_by_its_declared_size(client, monkeypatch):
    monkeypatch.setattr(settings, "knowledge_max_file_bytes", 100)
    response = upload(client, data=b"x" * 101)
    assert response.status_code == 413 and "too large" in response.json()["detail"]


def test_a_file_over_the_limit_is_refused_even_when_its_size_is_not_declared(client, monkeypatch):
    monkeypatch.setattr(settings, "knowledge_max_file_bytes", 100)
    chunks = iter([b"x" * 60, b"x" * 60])  # sent in pieces, with no Content-Length
    response = client.post(f"{URL}?filename=big.txt", content=chunks, headers=OCTET)
    assert response.status_code == 413


@pytest.mark.parametrize("query", ["", "?filename=", "?filename=" + "a" * 300 + ".txt"])
def test_the_file_name_is_required_and_limited(client, query):
    assert client.post(URL + query, content=POLICY, headers=OCTET).status_code == 422


def test_a_file_name_with_a_folder_path_keeps_only_the_name(client):
    body = client.post(f"{URL}?filename=..%2F..%2Fetc%2Fpolicy.txt", content=POLICY, headers=OCTET).json()
    assert body["filename"] == "policy.txt"


def test_a_busy_ai_gives_a_safe_answer_and_saves_nothing(client, db):
    class Busy(FakeEmbeddingService):
        def embed_documents(self, texts):
            raise AIUnavailableError("raw provider detail: quota exceeded for key abc123")

    app.dependency_overrides[get_embedding_service] = lambda: Busy()
    before = count(db, KnowledgeDocument)
    response = upload(client)
    assert response.status_code == 503
    assert "abc123" not in response.text and "provider" not in response.text
    assert count(db, KnowledgeDocument) == before
    app.dependency_overrides[get_embedding_service] = lambda: FakeEmbeddingService()
    assert upload(client).status_code == 201  # retrying the same file works


def test_nobody_is_let_in_without_signing_in(db, folder):
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_embedding_service] = lambda: FakeEmbeddingService()
    app.dependency_overrides[get_storage] = lambda: LocalFileStorage(folder)
    try:
        anonymous = TestClient(app)
        assert upload(anonymous).status_code == 401
        assert anonymous.get(URL).status_code == 401
        assert anonymous.delete(f"{URL}/{uuid.uuid4()}").status_code == 401
    finally:
        app.dependency_overrides.clear()


def test_the_development_header_is_refused_outside_development(client, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    assert upload(client).status_code == 401
    assert client.get(URL).status_code == 401


def test_the_project_in_the_address_decides_not_the_query(client, db):
    other = Project(name="Other")
    db.add(other)
    db.flush()
    response = client.post(f"{URL}?filename=policy.txt&project_id={other.id}", content=POLICY, headers=OCTET)
    assert response.status_code == 201
    saved = db.scalar(select(KnowledgeDocument).where(KnowledgeDocument.id == response.json()["id"]))
    assert saved.project_id == DEFAULT_PROJECT_ID  # the extra parameter was ignored


def _as(db, folder, role, project_id=DEFAULT_PROJECT_ID):
    """A client for a new person holding `role` in `project_id` (None: not a member of it)."""
    person = uuid.uuid4()
    if role:
        grant_role(db, project_id, person, role)
        db.commit()
    return TestClient(app, headers={"X-Dev-User-Id": str(person)})


def test_staff_may_look_but_not_change_and_admin_may_change(client, db, folder):
    document_id = upload(client).json()["id"]
    staff, admin = _as(db, folder, "staff"), _as(db, folder, "admin")
    assert [d["id"] for d in staff.get(URL).json()["documents"]] == [document_id]
    assert upload(staff, "x.txt").status_code == 403
    assert staff.delete(f"{URL}/{document_id}").status_code == 403
    assert upload(admin, "admin.txt", b"# Gifts\n\nGift cards last a year.").status_code == 201
    assert admin.delete(f"{URL}/{document_id}").status_code == 204


def test_a_non_member_gets_not_found_for_a_real_and_a_missing_project(client, db, folder):
    outsider = _as(db, folder, None)
    missing = f"/api/projects/{uuid.uuid4()}/knowledge/documents"
    assert upload(outsider).status_code == 404
    for base in (URL, missing):
        assert outsider.get(base).status_code == 404
        assert outsider.delete(f"{base}/{uuid.uuid4()}").status_code == 404
    assert outsider.post(f"{missing}?filename=a.txt", content=POLICY, headers=OCTET).status_code == 404


def test_a_refused_upload_saves_nothing(client, db, folder):
    before = count(db, KnowledgeDocument)
    assert upload(_as(db, folder, "staff")).status_code == 403
    assert upload(_as(db, folder, None)).status_code == 404
    assert count(db, KnowledgeDocument) == before


def test_one_project_cannot_list_or_delete_another_projects_documents(client, db, folder):
    document_id = upload(client).json()["id"]
    other = Project(name="Other")
    db.add(other)
    db.flush()
    grant_role(db, other.id, ME, "owner")  # the same person owns both projects
    db.commit()
    other_url = f"/api/projects/{other.id}/knowledge/documents"
    assert client.get(other_url).json() == {"documents": []}
    assert client.delete(f"{other_url}/{document_id}").status_code == 404
    assert [d["id"] for d in client.get(URL).json()["documents"]] == [document_id]


def test_deleting_something_that_does_not_exist_is_404(client):
    assert client.delete(f"{URL}/{uuid.uuid4()}").status_code == 404
    assert client.delete(f"{URL}/not-a-uuid").status_code == 422


def test_cors_allows_the_browser_to_delete(client):
    response = client.options(
        f"{URL}/{uuid.uuid4()}",
        headers={"Origin": settings.cors_origins[0], "Access-Control-Request-Method": "DELETE"},
    )
    assert response.status_code == 200 and "DELETE" in response.headers["access-control-allow-methods"]
