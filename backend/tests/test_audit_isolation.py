"""Audit 2026-12-29: real records of one project, reached for through another project's addresses and sessions.

The same person owns both projects, so only the record-to-project link can stop them. Real PostgreSQL, rolled back.
"""

import base64
from datetime import datetime, timedelta, timezone

from app.knowledge.embeddings import FakeEmbeddingService
from app.knowledge.service import ingest_document
from app.knowledge.storage import LocalFileStorage
from app.members import grant_role
from app.models import Conversation, KnowledgeChunk, KnowledgeDocument, Message, PendingAction, SupportRequest
from app.sessions import create_session
from test_dashboard_boundaries import api, db, h, make_project  # noqa: F401 (pytest fixtures)

SITE = "https://isolation.example.test"


def fill(db, project, tmp_path):
    """One of everything a dashboard or a visitor can name by id."""
    pid = project["id"]
    visitor, token = create_session(db, pid, SITE)
    conversation = Conversation(project_id=pid, session_id=visitor.id)
    db.add(conversation)
    db.flush()
    db.add(Message(conversation_id=conversation.id, project_id=pid, role="user", content="private words of this shop"))
    support = SupportRequest(project_id=pid, session_id=visitor.id, conversation_id=conversation.id, reason="private reason")
    proposal = dict(
        project_id=pid, session_id=visitor.id, conversation_id=conversation.id, kind="return_request", parameters={},
        params_hash="0" * 64, history=[], expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    sent = PendingAction(order_number="1001", status="executed", **proposal)
    waiting = PendingAction(order_number="1002", status="pending", **proposal)
    db.add_all([support, sent, waiting])
    db.commit()
    document = ingest_document(
        db, project_id=pid, filename="secret.txt", data=b"private policy of this shop", embedder=FakeEmbeddingService(),
        storage=LocalFileStorage(tmp_path),
    )
    return {
        "token": token, "conversation": conversation.id, "support": support.id, "sent": sent.id, "waiting": waiting.id,
        "document": document.id,
    }


def test_another_projects_records_cannot_be_read_or_changed_from_the_dashboard(api, db, tmp_path):
    mine, theirs = make_project(api, db, "Mine"), make_project(api, db, "Theirs")
    owner = mine["owner"]
    grant_role(db, theirs["id"], owner, "owner")
    db.commit()
    records = fill(db, theirs, tmp_path)
    base = f"/api/projects/{mine['id']}"

    attempts = [
        api.get(f"{base}/conversations/{records['conversation']}", headers=h(owner)),
        api.delete(f"{base}/knowledge/documents/{records['document']}", headers=h(owner)),
        api.patch(f"{base}/support-requests/{records['support']}", json={"status": "handled"}, headers=h(owner)),
        api.patch(f"{base}/return-requests/{records['sent']}", json={"reviewed": True}, headers=h(owner)),
    ]
    assert [r.status_code for r in attempts] == [404, 404, 404, 404], [r.text for r in attempts]

    for listing in ("conversations", "knowledge/documents", "support-requests?status=all", "return-requests?status=all", "usage"):
        text = api.get(f"{base}/{listing}", headers=h(owner)).text
        assert "private" not in text and "secret" not in text, listing
        assert not any(str(value) in text for key, value in records.items() if key != "token"), listing

    db.expire_all()
    assert db.get(SupportRequest, records["support"]).status == "open"
    assert db.get(KnowledgeDocument, records["document"]) is not None
    assert db.query(KnowledgeChunk).filter_by(document_id=records["document"]).count() > 0


def test_a_visitor_of_one_project_cannot_touch_another_projects_chat_or_proposals(api, db, tmp_path):
    mine, theirs = make_project(api, db, "Mine"), make_project(api, db, "Theirs")
    records = fill(db, theirs, tmp_path)
    _, my_token = create_session(db, mine["id"], SITE)
    db.commit()
    headers = {"X-Session-Token": my_token, "Origin": SITE}

    attempts = [
        api.get(f"/api/conversations/{records['conversation']}/messages", headers=headers),
        api.post(f"/api/actions/{records['waiting']}/confirm", headers=headers),
        api.post(f"/api/actions/{records['waiting']}/cancel", headers=headers),
        api.post("/api/chat", json={"message": "hello", "conversation_id": str(records["conversation"])}, headers=headers),
    ]
    assert [r.status_code for r in attempts] == [404, 404, 404, 404], [r.text for r in attempts]
    assert not any("private" in r.text for r in attempts)

    # Naming the other project in the request changes nothing: the project comes from the signed token.
    forged = f"/api/conversations/{records['conversation']}/messages?project_id={theirs['id']}"
    assert api.get(forged, headers={**headers, "X-Project-Id": str(theirs["id"])}).status_code == 404

    # A token re-pointed at the other project (same signature, other project id inside) is refused.
    version, payload, signature = my_token.split(".")
    raw = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
    moved = base64.urlsafe_b64encode(raw[:16] + theirs["id"].bytes).rstrip(b"=").decode()
    response = api.get(f"/api/conversations/{records['conversation']}/messages", headers={**headers, "X-Session-Token": f"{version}.{moved}.{signature}"})
    assert response.status_code == 401, response.text
    db.expire_all()
    assert db.get(PendingAction, records["waiting"]).status == "pending"
    assert db.query(Message).filter_by(conversation_id=records["conversation"]).count() == 1
