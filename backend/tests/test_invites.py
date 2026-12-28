"""Phase 7, step 3 (plan task 7.10): inviting people to a project by email.

Signing in uses throwaway Neon Auth-style tokens (see test_login.py), and Neon Auth's record of how an account signs in is
stood in for. Real PostgreSQL in a rolled-back transaction.
"""

import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import app.auth as auth
from app.config import settings
from app.db import engine, get_db
from app.main import app
from app.models import ProjectInvite, ProjectMember
from test_login import AUTH_URL, KEY, SITE, bearer, token

URL = "/api/projects"
ASKED: list[str] = []  # each time an account's sign-in methods were looked up, in this test


def fake_methods(db, auth_user_id: str) -> set[str]:
    ASKED.append(auth_user_id)
    return {"google", "credential"} if auth_user_id.startswith("user_password") else {"google"}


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
def api(db, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setattr(settings, "neon_auth_url", AUTH_URL)
    monkeypatch.setattr(settings, "cors_origins", [SITE])
    monkeypatch.setattr(auth, "_signing_key", lambda t, issuer: KEY.public_key())
    monkeypatch.setattr(auth, "_sign_in_methods", fake_methods)
    ASKED.clear()
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def person(name: str, *, verified: bool | None = True, email: str | None = None) -> dict[str, str]:
    """Headers of a signed-in person (first use creates their user). `verified=None`: the token says nothing about it."""
    extra = {"emailVerified": verified}
    return bearer(token(f"user_{name}", email=email or f"{name}@example.test", **extra))


@pytest.fixture
def shop(api):
    """Project owned by Ana, who also has an admin (Ben) and a staff member (Cy)."""
    ana, ben, cy = person("ana"), person("ben"), person("cy")
    project = api.post(URL, json={"name": "Invite Shop"}, headers=ana).json()["id"]
    ids = {n: api.get("/api/me", headers=h).json()["id"] for n, h in (("ben", ben), ("cy", cy))}
    api.post(f"{URL}/{project}/members", json={"user_id": ids["ben"], "role": "admin"}, headers=ana)
    api.post(f"{URL}/{project}/members", json={"user_id": ids["cy"], "role": "staff"}, headers=ana)
    return {"id": project, "base": f"{URL}/{project}", "ana": ana, "ben": ben, "cy": cy}


def invite(api, shop, who, email="newbie@example.test", role="staff"):
    return api.post(f"{shop['base']}/invites", json={"email": email, "role": role}, headers=shop[who])


# ---------------------------------------------------------------- who may invite


def test_owner_and_admin_can_invite_and_see_open_invites(api, shop):
    first = invite(api, shop, "ana", "Newbie@Example.test", "admin")
    assert first.status_code == 201 and first.json()["email"] == "newbie@example.test"  # stored lower-case
    assert invite(api, shop, "ben", "other@example.test", "staff").status_code == 201
    listed = api.get(f"{shop['base']}/invites", headers=shop["ana"]).json()["invites"]
    assert sorted(i["email"] for i in listed) == ["newbie@example.test", "other@example.test"]


def test_staff_and_strangers_cannot_invite_or_list(api, shop):
    assert invite(api, shop, "cy").status_code == 403
    assert api.get(f"{shop['base']}/invites", headers=shop["cy"]).status_code == 403
    stranger = person("stranger")
    assert api.post(f"{shop['base']}/invites", json={"email": "x@example.test", "role": "staff"}, headers=stranger).status_code == 404
    assert api.get(f"{shop['base']}/invites", headers=stranger).status_code == 404


def test_only_an_owner_may_invite_an_owner(api, shop):
    assert invite(api, shop, "ben", role="owner").status_code == 403
    assert invite(api, shop, "ana", role="owner").status_code == 201


def test_bad_requests_are_refused(api, shop):
    base = shop["base"]
    assert api.post(f"{base}/invites", json={"email": "not an email", "role": "staff"}, headers=shop["ana"]).status_code == 422
    assert api.post(f"{base}/invites", json={"email": "a@example.test", "role": "boss"}, headers=shop["ana"]).status_code == 422
    assert api.post(f"{base}/invites", json={"email": "a@example.test", "role": "staff", "x": 1}, headers=shop["ana"]).status_code == 422
    assert api.get(f"{base}/invites", headers=shop["ana"]).json()["invites"] == []


def test_duplicates_and_existing_members_are_refused(api, shop):
    assert invite(api, shop, "ana", "new@example.test").status_code == 201
    assert invite(api, shop, "ana", "NEW@example.test").status_code == 409  # same address, any case
    assert invite(api, shop, "ana", "cy@example.test").status_code == 409  # already a member


# ---------------------------------------------------------------- cancelling


def test_an_invite_can_be_cancelled_only_inside_its_own_project(api, shop):
    created = invite(api, shop, "ana").json()
    other = person("zed")
    other_project = api.post(URL, json={"name": "Other"}, headers=other).json()["id"]
    assert api.delete(f"{URL}/{other_project}/invites/{created['id']}", headers=other).status_code == 404
    assert api.delete(f"{shop['base']}/invites/{created['id']}", headers=shop["ben"]).status_code == 204
    assert api.delete(f"{shop['base']}/invites/{created['id']}", headers=shop["ana"]).status_code == 404
    assert api.get(f"{shop['base']}/invites", headers=shop["ana"]).json()["invites"] == []


def test_an_admin_cannot_cancel_an_owner_invite(api, shop):
    created = invite(api, shop, "ana", role="owner").json()
    assert api.delete(f"{shop['base']}/invites/{created['id']}", headers=shop["ben"]).status_code == 403
    assert api.delete(f"{shop['base']}/invites/{created['id']}", headers=shop["cy"]).status_code == 403
    assert api.delete(f"{shop['base']}/invites/{created['id']}", headers=shop["ana"]).status_code == 204


# ---------------------------------------------------------------- accepting at sign-in


def test_signing_in_with_the_verified_invited_email_joins_the_project_once(api, shop, db):
    invite(api, shop, "ana", "Dana@Example.test", "admin")
    dana = person("dana", email="dana@example.test")  # the address Clerk reports, any case
    assert api.get(URL, headers=dana).json()["projects"][0]["my_role"] == "admin"
    assert api.get(f"{shop['base']}/invites", headers=shop["ana"]).json()["invites"] == []  # single use
    assert api.get(URL, headers=dana).status_code == 200
    members = api.get(f"{shop['base']}/members", headers=shop["ana"]).json()["members"]
    assert sorted(m["email"] for m in members if m["email"]) == ["ana@example.test", "ben@example.test", "cy@example.test", "dana@example.test"]


def test_an_unverified_or_unreported_verification_joins_nothing(api, shop, db):
    invite(api, shop, "ana", "eve@example.test")
    for verified in (False, None):
        eve = person("eve", verified=verified)
        assert api.get(URL, headers=eve).json()["projects"] == []
        assert api.get(f"{shop['base']}", headers=eve).status_code == 404
    assert db.scalar(select(func.count()).select_from(ProjectInvite)) == 1  # still waiting


def test_another_address_does_not_use_the_invite(api, shop):
    invite(api, shop, "ana", "right@example.test")
    assert api.get(URL, headers=person("wrong", email="wrong@example.test")).json()["projects"] == []


def test_an_invite_never_changes_the_role_of_an_existing_member(api, shop, db):
    # Ben is already admin; an owner invite for his address (added directly) must not promote him.
    db.add(ProjectInvite(project_id=uuid.UUID(shop["id"]), email="ben@example.test", role="owner", invited_by=uuid.uuid4(),
                         expires_at=datetime.now(timezone.utc) + timedelta(days=1)))
    db.flush()
    assert api.get(URL, headers=shop["ben"]).json()["projects"][0]["my_role"] == "admin"


def test_one_email_can_be_invited_to_two_projects_and_gets_exactly_those(api, shop):
    other = person("zed")
    other_project = api.post(URL, json={"name": "Second"}, headers=other).json()["id"]
    invite(api, shop, "ana", "multi@example.test", "staff")
    api.post(f"{URL}/{other_project}/invites", json={"email": "multi@example.test", "role": "admin"}, headers=other)
    roles = {p["id"]: p["my_role"] for p in api.get(URL, headers=person("multi", email="multi@example.test")).json()["projects"]}
    assert roles == {shop["id"]: "staff", other_project: "admin"}


# ---------------------------------------------------------------- expiry


def _expire(db, project_id):
    past = datetime.now(timezone.utc) - timedelta(days=1)
    db.execute(update(ProjectInvite).where(ProjectInvite.project_id == uuid.UUID(project_id)).values(created_at=past - timedelta(days=14), expires_at=past))
    db.flush()


def test_an_expired_invite_is_hidden_unusable_and_can_be_replaced(api, shop, db):
    invite(api, shop, "ana", "late@example.test")
    _expire(db, shop["id"])
    assert api.get(f"{shop['base']}/invites", headers=shop["ana"]).json()["invites"] == []
    assert api.get(URL, headers=person("late", email="late@example.test")).json()["projects"] == []
    assert invite(api, shop, "ana", "late@example.test").status_code == 201  # a fresh invite replaces the dead one
    assert api.get(URL, headers=person("late", email="late@example.test")).json()["projects"][0]["my_role"] == "staff"


# ---------------------------------------------------------------- the database itself


def test_the_database_refuses_a_bad_role_a_backwards_expiry_and_a_duplicate(db, api, shop):
    project = uuid.UUID(shop["id"])
    now = datetime.now(timezone.utc)
    for values in (
        {"role": "boss", "expires_at": now + timedelta(days=1)},
        {"role": "staff", "expires_at": now - timedelta(days=1)},
    ):
        with pytest.raises(IntegrityError):
            with db.begin_nested():
                db.add(ProjectInvite(project_id=project, email="x@example.test", invited_by=uuid.uuid4(), **values))
                db.flush()
    ok = dict(project_id=project, email="Same@example.test", role="staff", invited_by=uuid.uuid4(), expires_at=now + timedelta(days=1))
    db.add(ProjectInvite(**ok))
    db.flush()
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            db.add(ProjectInvite(**{**ok, "email": "same@EXAMPLE.test"}))
            db.flush()


def test_deleting_a_project_removes_its_invites(db, api, shop):
    invite(api, shop, "ana")
    from app.models import Project

    db.delete(db.get(Project, uuid.UUID(shop["id"])))
    db.flush()
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(ProjectInvite).where(ProjectInvite.project_id == uuid.UUID(shop["id"]))) == 0
    assert db.scalar(select(func.count()).select_from(ProjectMember).where(ProjectMember.project_id == uuid.UUID(shop["id"]))) == 0


def test_accounts_are_looked_up_only_when_an_invitation_is_waiting(api, shop):
    ASKED.clear()
    person_headers = person("zed")
    api.get("/api/me", headers=person_headers)
    assert ASKED == []
    assert invite(api, shop, "ana", email="zed@example.test").status_code == 201
    api.get("/api/me", headers=person_headers)
    assert ASKED == ["user_zed"]
    api.get("/api/me", headers=person_headers)  # the invitation is used up
    assert ASKED == ["user_zed"]


def test_an_account_that_also_has_a_password_cannot_use_an_invitation(api, shop):
    """Someone who registered another person's address with a password must not inherit that person's invitation."""
    assert invite(api, shop, "ana", email="password_victim@example.test").status_code == 201
    headers = person("password_victim")
    assert api.get("/api/me", headers=headers).status_code == 200
    assert api.get("/api/projects", headers=headers).json()["projects"] == []


def test_removing_or_demoting_someone_cancels_the_invitations_they_may_no_longer_send(api, shop):
    ben = api.get("/api/me", headers=shop["ben"]).json()["id"]
    assert invite(api, shop, "ben", "bens-other@example.test", "admin").status_code == 201
    assert invite(api, shop, "ana", "friend@example.test").status_code == 201
    assert api.delete(f"{shop['base']}/members/{ben}", headers=shop["ana"]).status_code in (200, 204)
    api.get("/api/me", headers=person("bens-other"))  # signing in must not let them back in
    assert api.get(shop["base"], headers=person("bens-other")).status_code == 404
    open_now = api.get(f"{shop['base']}/invites", headers=shop["ana"]).json()
    assert "bens-other@example.test" not in str(open_now) and "friend@example.test" in str(open_now)
