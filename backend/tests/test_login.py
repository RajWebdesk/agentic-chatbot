"""Phase 7, step 1 (plan task 7.1; decisions D-082, D-096): dashboard login with Supabase Auth tokens.

No network and no Supabase account: tests sign tokens with a throwaway key and stand in for Supabase's key server.
Real PostgreSQL in a rolled-back transaction.
"""

import time
import uuid
from collections.abc import Iterator

import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import app.auth as auth
from app.auth import AuthError
from app.config import settings
from app.db import engine, get_db
from app.main import app
from app.models import User

SUPABASE = "https://abc.supabase.co"
ISSUER = f"{SUPABASE}/auth/v1"
SITE = "http://localhost:3000"
KEY = ec.generate_private_key(ec.SECP256R1())
OTHER_KEY = ec.generate_private_key(ec.SECP256R1())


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
def client(db, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setattr(settings, "supabase_url", SUPABASE)
    monkeypatch.setattr(settings, "cors_origins", [SITE])
    monkeypatch.setattr(auth, "_signing_key", lambda token, issuer: KEY.public_key())  # Supabase's key server, replaced
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def token(sub="user_abc", key=KEY, algorithm="ES256", **overrides) -> str:
    now = int(time.time())
    claims = {
        "sub": sub, "iss": ISSUER, "aud": "authenticated", "role": "authenticated", "iat": now, "exp": now + 60,
        "email": "ana@example.test", "app_metadata": {"provider": "google", "providers": ["google"]},
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm=algorithm)


def bearer(value: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {value}"}


def me(client, **headers):
    return client.get("/api/me", headers=headers)


# ---------------------------------------------------------------- accepting a good token


def test_a_valid_token_signs_the_person_in_and_creates_their_user_once(client, db):
    first = me(client, **bearer(token()))
    assert first.status_code == 200, first.text
    assert first.json()["email"] == "ana@example.test"
    second = me(client, **bearer(token()))
    assert second.json()["id"] == first.json()["id"]
    assert db.scalar(select(func.count()).select_from(User).where(User.auth_user_id == "user_abc")) == 1


def test_two_supabase_users_are_two_different_people(client):
    one = me(client, **bearer(token("user_one"))).json()["id"]
    two = me(client, **bearer(token("user_two"))).json()["id"]
    assert one != two


def test_a_changed_email_is_kept_and_a_missing_one_changes_nothing(client, db):
    me(client, **bearer(token()))
    me(client, **bearer(token(email="new@example.test")))
    assert db.scalar(select(User.email).where(User.auth_user_id == "user_abc")) == "new@example.test"
    me(client, **bearer(token(email=None)))
    assert db.scalar(select(User.email).where(User.auth_user_id == "user_abc")) == "new@example.test"


def test_an_rsa_signed_token_is_accepted_too(client, monkeypatch):
    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(auth, "_signing_key", lambda token, issuer: rsa_key.public_key())
    assert me(client, **bearer(token(key=rsa_key, algorithm="RS256"))).status_code == 200
    assert me(client, **bearer(token())).status_code == 401  # an ES256 header against an RSA key: refused, not a crash


# ---------------------------------------------------------------- refusing bad tokens


def test_tokens_that_must_be_refused(client):
    now = int(time.time())
    bad = {
        "expired": token(exp=now - 3600, iat=now - 7200),
        "another issuer": token(iss="https://evil.example.test"),
        "no issuer": token(iss=None),
        "no subject": token(sub=None),
        "no expiry": token(exp=None),
        "signed by another key": token(key=OTHER_KEY),
        "another audience": token(aud="anon"),
        "no audience": token(aud=None),
        "the public or service key's role": token(role="anon"),
        "no role": token(role=None),
        "an anonymous visitor": token(is_anonymous=True),
        "not yet valid": token(nbf=now + 3600),
        "empty subject": token(sub=""),
        "garbage": "not.a.token",
        "empty": "x",
    }
    for name, value in bad.items():
        assert me(client, **bearer(value)).status_code == 401, name


def test_the_algorithm_cannot_be_chosen_by_the_token(client):
    # Classic attack: sign with HS256 using the PUBLIC key as the secret. It must not be accepted.
    from cryptography.hazmat.primitives import serialization

    public_pem = KEY.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    now = int(time.time())
    import base64, hashlib, hmac, json  # the token is built by hand: PyJWT itself refuses to HS256-sign with a PEM key

    def b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    head = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = b64(json.dumps({"sub": "user_evil", "iss": ISSUER, "iat": now, "exp": now + 60}).encode())
    signature = b64(hmac.new(public_pem, f"{head}.{body}".encode(), hashlib.sha256).digest())
    assert me(client, **bearer(f"{head}.{body}.{signature}")).status_code == 401
    unsigned = f"{b64(json.dumps({'alg': 'none'}).encode())}.{body}."
    assert me(client, **bearer(unsigned)).status_code == 401


def test_a_refused_token_creates_no_user(client, db):
    me(client, **bearer(token("user_nobody", key=OTHER_KEY)))
    assert db.scalar(select(func.count()).select_from(User).where(User.auth_user_id == "user_nobody")) == 0


def test_an_oversized_token_and_other_schemes_are_refused(client):
    assert me(client, **bearer("a" * 9000)).status_code == 401
    assert me(client, Authorization=f"Basic {token()}").status_code == 401
    assert me(client, Authorization=token()).status_code == 401


def test_no_credentials_at_all_is_401(client):
    assert me(client).status_code == 401
    assert client.get("/api/projects").status_code == 401


# ---------------------------------------------------------------- failing closed


def test_without_supabase_settings_every_token_gets_503(client, monkeypatch):
    for value in (None, "", "   ", "http://abc.supabase.co", "abc.supabase.co"):
        monkeypatch.setattr(settings, "supabase_url", value)
        assert me(client, **bearer(token())).status_code == 503, value


def test_unreachable_keys_give_503_not_a_free_pass(client, monkeypatch):
    def down(token, issuer):
        raise AuthError(auth.KEYS_UNAVAILABLE, 503)

    monkeypatch.setattr(auth, "_signing_key", down)
    assert me(client, **bearer(token())).status_code == 503


def test_a_bearer_token_never_falls_back_to_the_development_header(client):
    response = me(client, **bearer(token(key=OTHER_KEY)), **{"X-Dev-User-Id": str(uuid.uuid4())})
    assert response.status_code == 401


# ---------------------------------------------------------------- the development header


def test_the_development_header_works_in_development_only(client, monkeypatch):
    who = str(uuid.uuid4())
    assert me(client, **{"X-Dev-User-Id": who}).json() == {"id": who, "email": None}
    assert me(client, **{"X-Dev-User-Id": "nope"}).status_code == 401
    monkeypatch.setattr(settings, "environment", "production")
    assert me(client, **{"X-Dev-User-Id": who}).status_code == 401
    assert client.get("/api/projects", headers={"X-Dev-User-Id": who}).status_code == 401


# ---------------------------------------------------------------- the whole path: token to role


def test_project_management_works_with_a_real_token_even_outside_development(client, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    ana, ben = bearer(token("user_ana")), bearer(token("user_ben", email="ben@example.test"))
    created = client.post("/api/projects", json={"name": "Ana Shop"}, headers=ana)
    assert created.status_code == 201 and created.json()["my_role"] == "owner"
    project = created.json()["id"]
    assert [p["id"] for p in client.get("/api/projects", headers=ana).json()["projects"]] == [project]
    assert client.get("/api/projects", headers=ben).json()["projects"] == []
    assert client.get(f"/api/projects/{project}", headers=ben).status_code == 404  # not a member: "not found"


def test_the_user_id_in_the_token_is_our_id_in_project_members(client, db):
    ana = bearer(token("user_ana"))
    project = client.post("/api/projects", json={"name": "Ana Shop"}, headers=ana).json()["id"]
    ana_id = client.get("/api/me", headers=ana).json()["id"]
    members = client.get(f"/api/projects/{project}/members", headers=ana).json()["members"]
    assert [(m["user_id"], m["role"]) for m in members] == [(ana_id, "owner")]


def test_the_browser_may_send_the_authorization_header(client):
    response = client.options(
        "/api/me",
        headers={"Origin": SITE, "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"},
    )
    assert response.status_code == 200 and "authorization" in response.headers["access-control-allow-headers"].lower()


# ---------------------------------------------------------------- is the email really theirs? (used for invitations)


def account(**changes) -> dict:
    identity = {"provider": "google", "identity_data": {"email": "Ana@Example.test", "email_verified": True}}
    identity.update(changes.pop("identity", {}))
    return {"id": "user_abc", "identities": [identity], **changes}


def confirmed(monkeypatch, reply, **token_changes) -> bool:
    monkeypatch.setattr(settings, "supabase_url", SUPABASE)
    monkeypatch.setattr(auth, "_signing_key", lambda token, issuer: KEY.public_key())

    def fetch(value, issuer):
        assert issuer == ISSUER
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(auth, "_fetch_account", fetch)
    value = token(**token_changes)
    return auth.email_is_confirmed(value, auth.verify_token(value))


def test_a_google_identity_with_the_same_verified_email_confirms_it(monkeypatch):
    assert confirmed(monkeypatch, account()) is True


def test_every_doubt_means_the_email_is_not_confirmed(monkeypatch):
    other = {"email": "boss@example.test", "email_verified": True}
    doubts = {
        "google reports another address (the account email was changed)": account(identity={"identity_data": other}),
        "not verified": account(identity={"identity_data": {"email": "ana@example.test", "email_verified": False}}),
        "an email-and-password identity": account(identity={"provider": "email"}),
        "another person's record": account(id="user_zzz"),
        "no identities": account(identities=None),
        "not a record": [],
        "Supabase unreachable": httpx2.ConnectError("down"),
        "not JSON": ValueError("bad"),
    }
    for name, reply in doubts.items():
        assert confirmed(monkeypatch, reply) is False, name


def test_a_user_cannot_confirm_themselves_through_user_metadata(monkeypatch):
    claims = {"app_metadata": {"providers": ["email"]}, "user_metadata": {"email_verified": True}}
    assert confirmed(monkeypatch, account(), **claims) is False


def test_supabase_is_asked_with_the_public_key_and_the_persons_own_token(monkeypatch):
    asked = {}

    def get(url, headers, timeout):
        asked.update(url=url, headers=headers)
        return httpx2.Response(200, json=account(), request=httpx2.Request("GET", url))

    monkeypatch.setattr(settings, "supabase_publishable_key", "sb_publishable_test")
    monkeypatch.setattr(auth.httpx2, "get", get)
    assert auth._fetch_account("the-token", ISSUER) == account()
    assert asked == {"url": f"{ISSUER}/user", "headers": {"apikey": "sb_publishable_test", "Authorization": "Bearer the-token"}}
