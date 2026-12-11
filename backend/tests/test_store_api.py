"""Phase 7, step 5 (plan tasks 7.6 and 7.14): connecting a store from the dashboard.

No real store is contacted: the check against Shopify is replaced. Real PostgreSQL in a rolled-back transaction.
"""

import uuid
from collections.abc import Iterator

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.commerce.adapter import CommerceError
from app.commerce.shopify.client import ShopifyStorefrontClient
from app.config import settings
from app.db import engine, get_db
from app.main import app
from app.members import grant_role
from app.models import StoreConnection
from app.routers.store import get_store_verifier
from app.security.crypto import TokenCipher
from app.stores.connections import StoreConnectionError, load_store_credentials
from app.stores.verify import CANNOT_CONNECT, verify_shopify_store

TOKEN = "shpat_" + "s3cr3t" * 5
SHOP = "my-shop.myshopify.com"


class Verifier:
    """Stands in for the real check: records what it was asked and answers like a store would."""

    def __init__(self) -> None:
        self.calls: list[tuple[uuid.UUID, str, str]] = []
        self.fail = False

    def __call__(self, project_id, domain, token):
        self.calls.append((project_id, domain, token))
        if self.fail:
            raise StoreConnectionError(CANNOT_CONNECT)
        return "Fake Shop"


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
def verifier() -> Verifier:
    return Verifier()


@pytest.fixture
def api(db, verifier, monkeypatch) -> Iterator[TestClient]:
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "token_encryption_key", SecretStr(key))
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_store_verifier] = lambda: verifier
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def h(user) -> dict[str, str]:
    return {"X-Dev-User-Id": str(user)}


@pytest.fixture
def team(api):
    owner, admin, staff, outsider = (uuid.uuid4() for _ in range(4))
    project = api.post("/api/projects", json={"name": "Store Shop"}, headers=h(owner)).json()["id"]
    base = f"/api/projects/{project}"
    api.post(f"{base}/members", json={"user_id": str(admin), "role": "admin"}, headers=h(owner))
    api.post(f"{base}/members", json={"user_id": str(staff), "role": "staff"}, headers=h(owner))
    return {"project": uuid.UUID(project), "url": f"{base}/store", "owner": owner, "admin": admin, "staff": staff, "outsider": outsider}


def connect(api, team, who="owner", domain=SHOP, token=TOKEN):
    return api.put(team["url"], json={"shop_domain": domain, "token": token}, headers=h(team[who]))


# ---------------------------------------------------------------- who may do what


def test_owner_and_admin_connect_staff_only_look_and_strangers_see_nothing(api, team):
    assert connect(api, team, "owner").status_code == 200
    assert connect(api, team, "admin").status_code == 200
    assert connect(api, team, "staff").status_code == 403
    assert connect(api, team, "outsider").status_code == 404
    assert api.get(team["url"], headers=h(team["staff"])).json()["connected"] is True
    assert api.get(team["url"], headers=h(team["outsider"])).status_code == 404
    assert api.delete(team["url"], headers=h(team["staff"])).status_code == 403
    assert api.delete(team["url"], headers=h(team["outsider"])).status_code == 404


def test_signing_in_is_required(api, team):
    assert api.get(team["url"]).status_code == 401
    assert api.put(team["url"], json={"shop_domain": SHOP, "token": TOKEN}).status_code == 401
    assert api.delete(team["url"]).status_code == 401


def test_a_refused_request_checks_nothing_and_saves_nothing(api, team, verifier, db):
    connect(api, team, "staff")
    connect(api, team, "outsider")
    assert verifier.calls == []
    assert db.scalar(select(StoreConnection).where(StoreConnection.project_id == team["project"])) is None


# ---------------------------------------------------------------- connecting


def test_connecting_checks_the_store_saves_it_sealed_and_never_returns_the_token(api, team, verifier, db):
    response = connect(api, team, domain="  HTTPS://My-Shop.myshopify.com/ ", token=f" {TOKEN} ")
    assert response.status_code == 200
    assert response.json()["connected"] is True and response.json()["shop_name"] == "Fake Shop"
    assert response.json()["shop_domain"] == SHOP
    assert verifier.calls == [(team["project"], SHOP, TOKEN)]
    assert TOKEN not in response.text and TOKEN not in api.get(team["url"], headers=h(team["owner"])).text
    row = db.scalar(select(StoreConnection).where(StoreConnection.project_id == team["project"]))
    assert TOKEN not in row.encrypted_token and row.status == "active"
    cipher = TokenCipher(settings.token_encryption_key.get_secret_value())
    assert load_store_credentials(db, cipher, project_id=team["project"]).token == TOKEN  # the backend can still open it


def test_a_store_that_refuses_the_token_saves_nothing(api, team, verifier, db):
    verifier.fail = True
    response = connect(api, team)
    assert response.status_code == 422 and response.json()["detail"] == CANNOT_CONNECT
    assert TOKEN not in response.text
    assert db.scalar(select(StoreConnection).where(StoreConnection.project_id == team["project"])) is None
    assert api.get(team["url"], headers=h(team["owner"])).json() == {
        "connected": False, "platform": None, "shop_domain": None, "status": None, "shop_name": None, "updated_at": None,
    }


@pytest.mark.parametrize("domain", ["shop.example.com", "my-shop.myshopify.com.evil.com", "http://x.myshopify.com/path", "", "a b.myshopify.com"])
def test_a_bad_address_is_refused_and_the_token_is_not_echoed(api, team, domain):
    response = connect(api, team, domain=domain)
    assert response.status_code == 422 and TOKEN not in response.text


@pytest.mark.parametrize("token", ["", "has space", "line\nbreak", "x" * 600, "tóken"])
def test_a_mispasted_token_is_refused_without_echoing_it(api, team, token):
    response = connect(api, team, token=token)
    assert response.status_code == 422
    assert token.strip() == "" or token not in response.text


def test_wrong_types_and_extra_fields_never_echo_what_was_sent(api, team):
    secret = "123456789012345678"
    for body in ({"shop_domain": SHOP, "token": int(secret)}, {"shop_domain": SHOP, "token": TOKEN, "project_id": secret}):
        response = api.put(team["url"], json=body, headers=h(team["owner"]))
        assert response.status_code == 422 and secret not in response.text and TOKEN not in response.text


def test_the_same_shop_cannot_serve_two_projects(api, team):
    assert connect(api, team).status_code == 200
    other_owner = uuid.uuid4()
    other = api.post("/api/projects", json={"name": "Other"}, headers=h(other_owner)).json()["id"]
    response = api.put(f"/api/projects/{other}/store", json={"shop_domain": SHOP, "token": TOKEN}, headers=h(other_owner))
    assert response.status_code == 409 and "Store Shop" not in response.text


def test_a_person_cannot_connect_a_store_to_a_project_they_are_not_in(api, team):
    owner_of_other = uuid.uuid4()
    api.post("/api/projects", json={"name": "Mine"}, headers=h(owner_of_other))
    assert api.put(team["url"], json={"shop_domain": SHOP, "token": TOKEN}, headers=h(owner_of_other)).status_code == 404


def test_without_an_encryption_key_nothing_is_saved_and_the_answer_is_503(api, team, monkeypatch, verifier):
    monkeypatch.setattr(settings, "token_encryption_key", None)
    assert connect(api, team).status_code == 503
    assert verifier.calls == []


def test_connecting_again_replaces_the_store_and_switches_it_back_on(api, team, db):
    connect(api, team)
    api.delete(team["url"], headers=h(team["owner"]))
    again = connect(api, team, domain="second-shop.myshopify.com", token="shpat_" + "n3w" * 8)
    assert again.json()["shop_domain"] == "second-shop.myshopify.com" and again.json()["connected"] is True
    assert len(db.scalars(select(StoreConnection).where(StoreConnection.project_id == team["project"])).all()) == 1


# ---------------------------------------------------------------- disconnecting


def test_disconnecting_switches_the_store_off_and_keeps_the_row(api, team, db):
    connect(api, team)
    assert api.delete(team["url"], headers=h(team["admin"])).status_code == 204
    state = api.get(team["url"], headers=h(team["owner"])).json()
    assert state["connected"] is False and state["status"] == "disabled"
    cipher = TokenCipher(settings.token_encryption_key.get_secret_value())
    assert load_store_credentials(db, cipher, project_id=team["project"]) is None  # the assistant can no longer use it
    assert api.delete(f"{team['url']}", headers=h(team["admin"])).status_code == 204  # idempotent for an existing row
    fresh = uuid.uuid4()
    other = api.post("/api/projects", json={"name": "NoStore"}, headers=h(fresh)).json()["id"]
    assert api.delete(f"/api/projects/{other}/store", headers=h(fresh)).status_code == 404


# ---------------------------------------------------------------- the real check (network replaced)


def test_the_real_check_names_the_shop_and_hides_what_the_store_said(monkeypatch):
    project = uuid.uuid4()
    monkeypatch.setattr(ShopifyStorefrontClient, "query", lambda self, q, *a, **k: {"shop": {"name": "Sneak"}})
    assert verify_shopify_store(project, SHOP, TOKEN) == "Sneak"

    def refuse(self, q, *a, **k):
        raise CommerceError(f"Shopify said: bad token {TOKEN}")

    monkeypatch.setattr(ShopifyStorefrontClient, "query", refuse)
    with pytest.raises(StoreConnectionError) as caught:
        verify_shopify_store(project, SHOP, TOKEN)
    assert str(caught.value) == CANNOT_CONNECT and TOKEN not in str(caught.value)
    with pytest.raises(StoreConnectionError):
        verify_shopify_store(project, "shop.example.com", TOKEN)  # only <name>.myshopify.com
