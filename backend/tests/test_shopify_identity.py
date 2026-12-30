"""Signed-in Shopify shoppers (D-106): only Shopify's signature can name a customer, and only for the owner's eyes."""

import hashlib
import hmac
import time
import uuid

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select

from app import shopify_identity
from app.config import settings
from app.db import get_db
from app.main import app
from app.models import SessionCustomer, ShopifyIdentity
from app.routers.identity import get_customer_fetcher
from app.security.crypto import get_token_cipher
from app.sessions import create_session
from app.stores.connections import disable_store_connection, save_admin_token, save_store_connection

SECRET = "shpss_" + "a1b2c3d4" * 4
SHOP = "identity-test.myshopify.com"
SITE = "https://identity-test.example.test"


@pytest.fixture(autouse=True)
def switched_on(monkeypatch):
    monkeypatch.setattr(settings, "shopify_identity_enabled", True)
    monkeypatch.setattr(settings, "token_encryption_key", SecretStr(Fernet.generate_key().decode()))


@pytest.fixture
def db():
    from app.db import SessionLocal, engine
    from sqlalchemy.orm import Session

    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    yield session
    session.close()
    outer.rollback()
    connection.close()


@pytest.fixture
def looked_up():
    return []


@pytest.fixture
def api(db, looked_up):
    def fetch(credentials, customer_id):
        looked_up.append((credentials.shop_domain, customer_id))
        return "Asha Example", "asha@example.test"

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_customer_fetcher] = lambda: fetch
    yield TestClient(app)
    app.dependency_overrides.clear()


def owner():
    return {"X-Dev-User-Id": str(uuid.uuid4())}


def make_store(api, db, headers, name="Identity", shop=SHOP, secret=SECRET, admin=True):
    project = api.post("/api/projects", json={"name": f"{name} {uuid.uuid4().hex[:6]}"}, headers=headers).json()
    project_id = uuid.UUID(project["id"])
    save_store_connection(db, get_token_cipher(), project_id=project_id, platform="shopify", shop_domain=shop, token_kind="storefront_private", token="storefront-token")
    if admin:
        save_admin_token(db, get_token_cipher(), project_id=project_id, token="admin-token")
    db.commit()
    if secret:
        assert api.put(f"/api/projects/{project_id}/store/identity", json={"secret": secret}, headers=headers).status_code == 200
    return project_id, project["public_widget_id"]


def signed(customer="7001", *, secret=SECRET, shop=SHOP, at=None, extra=()):
    params = [("shop", shop), ("logged_in_customer_id", customer), ("path_prefix", "/apps/askbott"), ("timestamp", str(int(at or time.time())))]
    params += list(extra)
    message = "".join(sorted(f"{k}={v}" for k, v in params))
    return params + [("signature", hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest())]


def ask(api, widget, params):
    return api.get(f"/api/shopify/proxy/{widget}/identity", params=params)


def visitor(db, project_id):
    row, token = create_session(db, project_id, SITE)
    db.commit()
    return row.id, {"X-Session-Token": token}


def link(api, widget, headers, customer="7001"):
    proof = ask(api, widget, signed(customer)).json()["proof"]
    return api.post("/api/identity", json={"proof": proof}, headers=headers)


def test_a_signed_in_shopper_is_shown_to_the_owner(api, db, looked_up):
    boss = owner()
    project_id, widget = make_store(api, db, boss)
    session_id, headers = visitor(db, project_id)
    answer = ask(api, widget, signed())
    assert answer.status_code == 200 and answer.json()["customer"] is True and answer.headers["cache-control"] == "no-store"
    assert "7001" not in answer.json()["who"]
    assert api.post("/api/chat", json={"message": "Hello"}, headers=headers).status_code == 200
    assert api.post("/api/identity", json={"proof": answer.json()["proof"]}, headers=headers).status_code == 204
    assert looked_up == [(SHOP, "7001")]

    (item,) = api.get(f"/api/projects/{project_id}/conversations", headers=boss).json()["conversations"]
    assert item["customer"] == {"id": "7001", "name": "Asha Example", "email": "asha@example.test"}
    assert api.get(f"/api/projects/{project_id}/conversations/{item['id']}", headers=boss).json()["customer"] == item["customer"]
    # The same person again changes nothing and asks the store nothing.
    assert link(api, widget, headers).status_code == 204 and len(looked_up) == 1
    assert api.get(f"/api/projects/{project_id}/store/identity", headers=boss).json()["last_confirmed_at"]


def test_a_guest_is_not_a_customer(api, db):
    project_id, widget = make_store(api, db, owner())
    assert ask(api, widget, signed("")).json() == {"customer": False}


def forged(params, key, value):
    return [(k, value if k == key else v) for k, v in params]


@pytest.mark.parametrize(
    "params",
    [
        forged(signed(), "logged_in_customer_id", "7002"),  # someone else's number
        forged(signed(), "signature", "0" * 64),
        forged(signed(), "signature", "é" * 64),
        [p for p in signed() if p[0] != "signature"],
        signed(secret="shpss_" + "f" * 32),  # signed with another app's secret
        signed(shop="another-shop.myshopify.com"),
        signed(at=time.time() - 3600),  # an old address
        signed(at=time.time() + 3600),
        signed("7001abc"),
        signed() + [("logged_in_customer_id", "7002")],
        [("logged_in_customer_id", "7002")] + signed(),
        signed(extra=[("logged_in_customer_id", "7002")]),  # even correctly signed over both
        [],
    ],
)
def test_anything_not_signed_by_shopify_is_refused(api, db, params):
    _, widget = make_store(api, db, owner())
    response = ask(api, widget, params)
    assert response.status_code == 403 and response.json() == {"detail": "This request could not be verified."}


def test_an_unknown_widget_and_a_store_without_a_secret_get_the_same_refusal(api, db):
    _, widget = make_store(api, db, owner(), secret=None)
    for address in (widget, "wid_unknown", "w" * 200):
        assert ask(api, address, signed()).status_code == 403


def test_a_proof_works_only_for_its_own_project_and_only_briefly(api, db):
    project_id, widget = make_store(api, db, owner())
    other_id, other_widget = make_store(api, db, owner(), name="Other", shop="other-shop.myshopify.com")
    _, headers = visitor(db, project_id)
    _, other_headers = visitor(db, other_id)
    proof = ask(api, widget, signed()).json()["proof"]
    assert api.post("/api/identity", json={"proof": proof}, headers=other_headers).status_code == 403
    old = shopify_identity.make_proof(project_id, "7001", now=time.time() - 600)
    head, _, signature = proof.rpartition(".")
    altered = f"{head.replace('.7001.', '.7002.')}.{signature}"
    for bad in (old, altered, proof[:-1], "", ".", "a.b.c.d", "é"):
        assert api.post("/api/identity", json={"proof": bad}, headers=headers).status_code == 403, bad
    assert api.post("/api/identity", json={"proof": "x" * 500}, headers=headers).status_code == 422
    assert api.post("/api/identity", json={"proof": proof}).status_code == 401  # no visitor session
    assert db.scalar(select(SessionCustomer).where(SessionCustomer.project_id.in_((project_id, other_id)))) is None


def test_one_session_never_becomes_a_second_customer(api, db):
    boss = owner()
    project_id, widget = make_store(api, db, boss)
    session_id, headers = visitor(db, project_id)
    assert link(api, widget, headers, "7001").status_code == 204
    assert link(api, widget, headers, "7002").status_code == 409
    assert db.scalar(select(SessionCustomer.customer_id).where(SessionCustomer.session_id == session_id)) == "7001"


def test_without_an_admin_token_only_the_number_is_kept(api, db, looked_up):
    project_id, widget = make_store(api, db, owner(), admin=False)
    session_id, headers = visitor(db, project_id)
    assert link(api, widget, headers).status_code == 204 and looked_up == []
    row = db.get(SessionCustomer, session_id)
    assert (row.customer_id, row.name, row.email) == ("7001", None, None)


def test_the_customer_is_never_given_to_the_assistant(api, db, monkeypatch):
    project_id, widget = make_store(api, db, owner())
    _, headers = visitor(db, project_id)
    assert link(api, widget, headers).status_code == 204
    from app.ai.fake import FakeAIService

    seen = []
    original = FakeAIService.generate

    def spy(self, *args, **kwargs):
        seen.append(repr((args, kwargs)))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(FakeAIService, "generate", spy)
    assert api.post("/api/chat", json={"message": "What is my name and email?"}, headers=headers).status_code == 200
    assert seen and not any(word in text for text in seen for word in ("Asha", "asha@example.test", "7001"))


def test_the_secret_is_sealed_never_returned_and_leaves_with_the_store(api, db):
    boss = owner()
    project_id, widget = make_store(api, db, boss)
    url = f"/api/projects/{project_id}/store/identity"
    assert SECRET not in db.get(ShopifyIdentity, project_id).encrypted_secret
    state = api.get(url, headers=boss)
    assert state.json() == {"available": True, "enabled": True, "last_confirmed_at": None} and SECRET not in state.text
    for bad in ("shpat_" + "a" * 32, "zqxj", "has a space in it 1234567", "x" * 600):
        response = api.put(url, json={"secret": bad}, headers=boss)
        assert response.status_code == 422 and bad not in response.text, bad
    config = api.get("/api/widget-config", headers={"X-Widget-Id": widget, "Origin": SITE})
    assert config.status_code == 403  # no website added yet
    api.post(f"/api/projects/{project_id}/origins", json={"origin": SITE}, headers=boss).raise_for_status()
    ours = {"X-Widget-Id": widget, "Origin": SITE}
    assert api.get("/api/widget-config", headers=ours).json()["shopify_identity"] is True

    disable_store_connection(db, project_id=project_id)
    db.commit()
    assert db.scalar(select(ShopifyIdentity).where(ShopifyIdentity.project_id == project_id)) is None
    assert "shopify_identity" not in api.get("/api/widget-config", headers=ours).json()
    assert ask(api, widget, signed()).status_code == 403


def test_switching_off_stops_recognising(api, db):
    boss = owner()
    project_id, widget = make_store(api, db, boss)
    url = f"/api/projects/{project_id}/store/identity"
    assert api.delete(url, headers=boss).status_code == 204
    assert api.delete(url, headers=boss).status_code == 404
    assert ask(api, widget, signed()).status_code == 403


def test_the_server_switch_hides_everything(api, db, monkeypatch):
    boss = owner()
    project_id, widget = make_store(api, db, boss)
    _, headers = visitor(db, project_id)
    assert link(api, widget, headers).status_code == 204
    assert api.post("/api/chat", json={"message": "Hello"}, headers=headers).status_code == 200
    monkeypatch.setattr(settings, "shopify_identity_enabled", False)
    url = f"/api/projects/{project_id}/store/identity"
    assert ask(api, widget, signed()).status_code == 404
    assert api.post("/api/identity", json={"proof": "x"}, headers=headers).status_code == 404
    assert api.put(url, json={"secret": SECRET}, headers=boss).status_code == 404
    assert api.get(url, headers=boss).json()["available"] is False
    (item,) = api.get(f"/api/projects/{project_id}/conversations", headers=boss).json()["conversations"]
    assert item["customer"] is None
