"""Phase 8, step 3 (tasks 8.10 and 8.12): three separate websites, each with its own project, as the widget uses them.

Everything goes through the public paths a browser uses (session, chat, history), with each website's own address as the
Origin header. The test proves that no website, widget id or token reaches another project's data.
"""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.factory import get_ai_service
from app.ai.fake import FakeAIService
from app.db import engine, get_db
from app.main import app
from app.models import Conversation, Message, UsageRecord
from app.projects import add_origin, create_project

SITES = {
    "alpha": "https://alpha-shop.example.test",
    "beta": "https://beta-shop.example.test",
    "gamma": "https://gamma-shop.example.test",
}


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
    app.dependency_overrides[get_ai_service] = lambda: FakeAIService()
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def sites(db):
    made = {}
    for name, origin in SITES.items():
        project = create_project(db, f"{name.title()} Shop")
        add_origin(db, project.id, origin)
        made[name] = {"project": project, "origin": origin, "widget": project.public_widget_id}
    db.commit()
    return made


def open_session(client, site, widget=None, origin=None):
    return client.post(
        "/api/session", headers={"X-Widget-Id": widget or site["widget"], "Origin": site["origin"] if origin is None else origin}
    )


@pytest.mark.no_auto_session
def test_each_website_chats_only_inside_its_own_project(client, db, sites):
    conversations = {}
    for name, site in sites.items():
        token = open_session(client, site).json()["session_token"]
        reply = client.post("/api/chat", json={"message": f"hello from {name}"}, headers={"X-Session-Token": token})
        assert reply.status_code == 200, name
        conversations[name] = (token, reply.json()["conversation_id"])

    for name, site in sites.items():  # every saved record belongs to the right project
        project_id = site["project"].id
        assert {c.project_id for c in db.scalars(select(Conversation).where(Conversation.id == conversations[name][1]))} == {project_id}
        texts = db.scalars(select(Message.content).where(Message.project_id == project_id, Message.role == "user")).all()
        assert texts == [f"hello from {name}"]
        assert db.scalar(select(UsageRecord.project_id).where(UsageRecord.project_id == project_id)) == project_id

    for name, (token, _) in conversations.items():  # nobody can read, or write into, another website's conversation
        for other, (_, other_conversation) in conversations.items():
            if other == name:
                continue
            read = client.get(f"/api/conversations/{other_conversation}/messages", headers={"X-Session-Token": token})
            write = client.post("/api/chat", json={"message": "x", "conversation_id": other_conversation}, headers={"X-Session-Token": token})
            assert (read.status_code, write.status_code) == (404, 404), (name, other)


@pytest.mark.no_auto_session
def test_a_widget_id_works_only_from_its_own_website(client, sites):
    alpha, beta = sites["alpha"], sites["beta"]
    assert open_session(client, alpha, origin=beta["origin"]).status_code == 403  # alpha's widget id pasted on beta's site
    assert open_session(client, beta, origin=alpha["origin"]).status_code == 403
    assert open_session(client, alpha, widget="wid_does_not_exist").status_code == 403
    # all refusals look the same, so nothing reveals which widget ids exist
    assert {open_session(client, alpha, origin=beta["origin"]).text, open_session(client, alpha, widget="wid_nope").text} == {
        '{"detail":"This website is not allowed to use this assistant."}'
    }


@pytest.mark.no_auto_session
@pytest.mark.parametrize(
    "origin",
    [
        "http://alpha-shop.example.test",  # not https
        "https://alpha-shop.example.test:8443",  # another port
        "https://www.alpha-shop.example.test",  # a subdomain
        "https://evil-alpha-shop.example.test",
        "https://alpha-shop.example.test.evil.test",
        "null",
        "",
    ],
)
def test_look_alike_websites_are_refused(client, sites, origin):
    assert open_session(client, sites["alpha"], origin=origin).status_code == 403


@pytest.mark.no_auto_session
def test_a_suspended_project_stops_answering_on_its_website_only(client, db, sites):
    tokens = {name: open_session(client, site).json()["session_token"] for name, site in sites.items()}
    sites["beta"]["project"].status = "suspended"
    db.commit()
    answers = {name: client.post("/api/chat", json={"message": "hi"}, headers={"X-Session-Token": token}).status_code for name, token in tokens.items()}
    assert answers == {"alpha": 200, "beta": 403, "gamma": 200}
    assert open_session(client, sites["beta"]).status_code == 403
