"""Phase 6, tasks 6.11 and 6.15 (offline part): two projects never see each other's data.

Covers what the other test files do not: the whole database shape, every record a chat leaves behind, store connections
and their encrypted tokens, and the absence of shared caches. The live two-store demo (6.15) is done by hand.
Real PostgreSQL in a rolled-back transaction; fake AI only.
"""

import pathlib
import uuid
from collections.abc import Iterator

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.ai.factory import get_ai_service
from app.ai.scripted import ScriptedAIService, call_tool, text
from app.db import engine, get_db
from app.main import app
from app.models import Conversation, Message, StoreConnection, ToolCall, UsageRecord
from app.projects import add_origin, create_project
from app.security.crypto import SecretsError, TokenCipher
from app.stores.connections import (
    StoreAlreadyConnectedError,
    disable_store_connection,
    load_store_credentials,
    save_store_connection,
)

ONE, TWO = "https://iso-one.example.test", "https://iso-two.example.test"
GOOD_TOKEN = "shpat_" + "a" * 32


@pytest.fixture
def db() -> Iterator[Session]:
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()


@pytest.fixture
def client(db) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def shops(db):
    one, two = create_project(db, "Iso One"), create_project(db, "Iso Two")
    add_origin(db, one.id, ONE)
    add_origin(db, two.id, TWO)
    db.commit()
    return one, two


def chat(client, project, origin, message, steps=None):
    ai = ScriptedAIService(steps or [call_tool("search_products", '{"query": "shoes"}'), text("done")])
    app.dependency_overrides[get_ai_service] = lambda: ai
    session = client.post("/api/session", headers={"X-Widget-Id": project.public_widget_id, "Origin": origin})
    assert session.status_code == 201, session.text
    token = session.json()["session_token"]
    response = client.post("/api/chat", json={"message": message}, headers={"X-Session-Token": token})
    assert response.status_code == 200, response.text
    return response.json(), token


# ---------------------------------------------------------------- the database shape


def test_every_project_table_has_a_non_null_project_id_and_a_foreign_key_on_it():
    inspector = inspect(engine)
    checked = []
    for table in inspector.get_table_names():
        columns = {c["name"]: c for c in inspector.get_columns(table)}
        if "project_id" not in columns or table == "projects":
            continue
        checked.append(table)
        assert columns["project_id"]["nullable"] is False, f"{table}.project_id may be empty"
        constrained = [fk["constrained_columns"] for fk in inspector.get_foreign_keys(table)]
        assert any("project_id" in cols for cols in constrained), f"{table} has no foreign key on project_id"
    # a new project-owned table must show up here, so it is not forgotten
    assert set(checked) >= {
        "project_settings", "project_origins", "project_members", "visitor_sessions", "conversations", "messages",
        "tool_calls", "store_connections", "knowledge_documents", "knowledge_chunks", "usage_records",
    }


def test_child_tables_point_at_their_parent_together_with_the_project():
    inspector = inspect(engine)
    expected = {
        "messages": "conversations",
        "tool_calls": "messages",
        "usage_records": "messages",
        "knowledge_chunks": "knowledge_documents",
        "conversations": "visitor_sessions",
    }
    for child, parent in expected.items():
        composite = [
            fk for fk in inspector.get_foreign_keys(child) if fk["referred_table"] == parent and "project_id" in fk["constrained_columns"]
        ]
        assert composite, f"{child} -> {parent} does not carry project_id"


def test_the_application_keeps_no_shared_caches():
    # A process-wide cache keyed by anything but the project could serve one project's data to another.
    banned = ("lru_cache", "functools.cache", "@cache")
    for path in pathlib.Path(__file__).resolve().parents[1].joinpath("app").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert not any(word in source for word in banned), f"{path.name} uses a cache: check it is keyed by project"


# ---------------------------------------------------------------- everything a chat leaves behind


def test_every_record_of_a_chat_belongs_to_the_visitors_project(client, db, shops):
    one, two = shops
    first, _ = chat(client, one, ONE, "shoes please")
    second, _ = chat(client, two, TWO, "shoes please")
    for project, reply in ((one, first), (two, second)):
        cid = uuid.UUID(reply["conversation_id"])
        conversation = db.get(Conversation, cid)
        assert conversation.project_id == project.id
        assert {m.project_id for m in db.scalars(select(Message).where(Message.conversation_id == cid))} == {project.id}
        assert {t.project_id for t in db.scalars(select(ToolCall).where(ToolCall.conversation_id == cid))} == {project.id}
        assert {u.project_id for u in db.scalars(select(UsageRecord).where(UsageRecord.conversation_id == cid))} <= {project.id}
    assert first["conversation_id"] != second["conversation_id"]


def test_a_visitors_token_and_conversation_id_open_nothing_in_the_other_project(client, shops):
    one, two = shops
    reply, token_one = chat(client, one, ONE, "hello", [text("hi")])
    _, token_two = chat(client, two, TWO, "hello", [text("hi")])
    cid = reply["conversation_id"]
    assert client.get(f"/api/conversations/{cid}/messages", headers={"X-Session-Token": token_one}).status_code == 200
    assert client.get(f"/api/conversations/{cid}/messages", headers={"X-Session-Token": token_two}).status_code == 404
    again = client.post("/api/chat", json={"message": "x", "conversation_id": cid}, headers={"X-Session-Token": token_two})
    assert again.status_code == 404


def test_the_website_of_the_other_project_does_not_move_an_open_session(client, db, shops):
    one, _ = shops
    _, token = chat(client, one, ONE, "hello", [text("hi")])
    ai = ScriptedAIService([text("hi")])
    app.dependency_overrides[get_ai_service] = lambda: ai
    reply = client.post("/api/chat", json={"message": "again"}, headers={"X-Session-Token": token, "Origin": TWO, "X-Widget-Id": shops[1].public_widget_id})
    assert reply.status_code == 200  # the session decides the project; the other project's headers change nothing
    cid = uuid.UUID(reply.json()["conversation_id"])
    assert db.get(Conversation, cid).project_id == one.id


# ---------------------------------------------------------------- store connections


def _cipher() -> TokenCipher:
    return TokenCipher(Fernet.generate_key().decode())


def test_each_project_has_its_own_store_and_one_shop_cannot_serve_two_projects(db, shops):
    one, two = shops
    cipher = _cipher()
    save_store_connection(db, cipher, project_id=one.id, platform="shopify", shop_domain="iso-one.myshopify.com", token_kind="storefront_private", token=GOOD_TOKEN)
    save_store_connection(db, cipher, project_id=two.id, platform="shopify", shop_domain="iso-two.myshopify.com", token_kind="storefront_private", token="shpat_" + "b" * 32)
    assert load_store_credentials(db, cipher, project_id=one.id).shop_domain == "iso-one.myshopify.com"
    assert load_store_credentials(db, cipher, project_id=two.id).shop_domain == "iso-two.myshopify.com"
    with pytest.raises(StoreAlreadyConnectedError):
        save_store_connection(db, cipher, project_id=two.id, platform="shopify", shop_domain="iso-one.myshopify.com", token_kind="storefront_private", token=GOOD_TOKEN)


def test_switching_one_projects_store_off_leaves_the_other_alone(db, shops):
    one, two = shops
    cipher = _cipher()
    save_store_connection(db, cipher, project_id=one.id, platform="shopify", shop_domain="iso-one.myshopify.com", token_kind="storefront_private", token=GOOD_TOKEN)
    save_store_connection(db, cipher, project_id=two.id, platform="shopify", shop_domain="iso-two.myshopify.com", token_kind="storefront_private", token="shpat_" + "b" * 32)
    disable_store_connection(db, project_id=one.id)
    assert load_store_credentials(db, cipher, project_id=one.id) is None
    assert load_store_credentials(db, cipher, project_id=two.id) is not None


def test_a_token_sealed_for_one_project_cannot_be_opened_as_another(db, shops):
    one, two = shops
    cipher = _cipher()
    save_store_connection(db, cipher, project_id=one.id, platform="shopify", shop_domain="iso-one.myshopify.com", token_kind="storefront_private", token=GOOD_TOKEN)
    save_store_connection(db, cipher, project_id=two.id, platform="shopify", shop_domain="iso-two.myshopify.com", token_kind="storefront_private", token="shpat_" + "b" * 32)
    row_one = db.scalar(select(StoreConnection).where(StoreConnection.project_id == one.id))
    row_two = db.scalar(select(StoreConnection).where(StoreConnection.project_id == two.id))
    row_two.encrypted_token = row_one.encrypted_token  # someone copies project one's sealed token into project two
    db.flush()
    with pytest.raises(SecretsError):
        load_store_credentials(db, cipher, project_id=two.id)
