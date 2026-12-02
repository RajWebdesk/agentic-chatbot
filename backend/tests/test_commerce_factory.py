"""Choosing the store adapter for a project, and the live store check script."""

import contextlib
import uuid
from collections.abc import Iterator

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.commerce.adapter import StoreNotConnectedError, StoreUnavailableError
from app.commerce.factory import get_commerce_adapter
from app.commerce.mock_store import MockCommerceAdapter
from app.commerce.shopify.adapter import ShopifyCommerceAdapter
from app.config import settings
from app.db import engine
from app.models import StoreConnection, DEFAULT_PROJECT_ID, Project
from app.security.crypto import TokenCipher
from app.stores.connections import disable_store_connection, save_store_connection
from scripts import check_store
from shopify_helpers import RUNNING, SLIPONS, SNEAKERS, TOKEN, FakeShopify, graphql, make_client


@pytest.fixture
def db() -> Iterator[Session]:
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    # Your development database may hold a REAL store connection. Inside this test's own
    # transaction (rolled back at the end, so the real row is never really deleted) start
    # from a clean slate, so tests do not depend on, or disturb, your real connection.
    session.execute(delete(StoreConnection))
    session.flush()
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()


@pytest.fixture
def cipher() -> TokenCipher:
    return TokenCipher(Fernet.generate_key().decode())


@pytest.fixture(autouse=True)
def real_stores_on(monkeypatch):
    """Tests normally force the fake store; these tests are about choosing the real one."""
    monkeypatch.setattr(settings, "commerce_use_real_store", True)
    monkeypatch.setattr(settings, "environment", "development")


def connect(db, cipher, project=DEFAULT_PROJECT_ID, shop="agentic-chatbot-dev.myshopify.com"):
    save_store_connection(db, cipher, project_id=project, platform="shopify", shop_domain=shop,
                          token_kind="storefront_private", token=TOKEN)


def adapter_for(db, cipher, project=DEFAULT_PROJECT_ID):
    return get_commerce_adapter(project, session_factory=lambda: contextlib.nullcontext(db), cipher_factory=lambda: cipher)


def new_project(db) -> uuid.UUID:
    project = Project(name="Another business")
    db.add(project)
    db.flush()
    return project.id


# --- which adapter ---


def test_a_connected_store_is_used(db, cipher):
    connect(db, cipher)
    assert isinstance(adapter_for(db, cipher), ShopifyCommerceAdapter)


def test_the_connection_credentials_reach_the_client(db, cipher):
    connect(db, cipher)
    client = adapter_for(db, cipher)._client
    assert client.shop_domain == "agentic-chatbot-dev.myshopify.com"
    assert TOKEN not in repr(client)


def test_without_a_connection_development_uses_the_fake_store(db, cipher):
    assert isinstance(adapter_for(db, cipher), MockCommerceAdapter)


def test_outside_development_a_project_without_a_connection_gets_nothing_not_fake_data(db, cipher, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    with pytest.raises(StoreNotConnectedError):
        adapter_for(db, cipher)


def test_a_project_the_fake_store_does_not_know_gets_nothing(db, cipher):
    with pytest.raises(StoreNotConnectedError):
        adapter_for(db, cipher, project=new_project(db))


def test_a_disabled_connection_is_not_used(db, cipher):
    connect(db, cipher)
    disable_store_connection(db, project_id=DEFAULT_PROJECT_ID)
    assert isinstance(adapter_for(db, cipher), MockCommerceAdapter)  # development fallback only


def test_one_project_never_gets_anothers_store(db, cipher):
    other = new_project(db)
    connect(db, cipher, project=other, shop="other-shop.myshopify.com")
    assert isinstance(adapter_for(db, cipher, project=other), ShopifyCommerceAdapter)
    assert adapter_for(db, cipher, project=other)._client.shop_domain == "other-shop.myshopify.com"
    assert isinstance(adapter_for(db, cipher), MockCommerceAdapter)  # the default project has none


def test_the_setting_can_force_the_fake_store(db, cipher, monkeypatch):
    connect(db, cipher)
    monkeypatch.setattr(settings, "commerce_use_real_store", False)
    assert isinstance(adapter_for(db, cipher), MockCommerceAdapter)


# --- a broken connection is an error, never a quiet switch to fake data ---


def test_a_connection_that_cannot_be_opened_is_an_error_not_fake_data(db, cipher):
    connect(db, cipher)
    wrong_key = TokenCipher(Fernet.generate_key().decode())
    with pytest.raises(StoreUnavailableError):
        adapter_for(db, wrong_key)


def test_a_missing_encryption_key_with_a_connection_is_an_error(db, cipher):
    connect(db, cipher)

    def no_key():
        from app.security.crypto import SecretsError
        raise SecretsError("TOKEN_ENCRYPTION_KEY is not set.")

    with pytest.raises(StoreUnavailableError):
        get_commerce_adapter(DEFAULT_PROJECT_ID, session_factory=lambda: contextlib.nullcontext(db), cipher_factory=no_key)


def test_a_missing_key_without_any_connection_does_not_matter(db):
    def no_key():
        raise AssertionError("the key must not be needed when there is no connection")

    adapter = get_commerce_adapter(DEFAULT_PROJECT_ID, session_factory=lambda: contextlib.nullcontext(db), cipher_factory=no_key)
    assert isinstance(adapter, MockCommerceAdapter)


# --- the live store check script (on a fake Shopify) ---


@pytest.fixture
def shop() -> FakeShopify:
    fake = FakeShopify()
    fake.products = {p["id"]: p for p in (SNEAKERS, SLIPONS, RUNNING)}
    fake.search_results = lambda text: [SLIPONS, SNEAKERS, RUNNING]
    return fake


def run_script(fake: FakeShopify, query=None, shop_answer=None):
    client = make_client(fake)
    adapter = ShopifyCommerceAdapter(client)
    if shop_answer is not None:
        fake.script = [shop_answer]
    return check_store.run_checks(client, adapter, query)


SHOP_OK = graphql({"shop": {"name": "Agentic Dev", "primaryDomain": {"url": "https://x.example"}, "paymentSettings": {"currencyCode": "INR"}}})


def test_the_check_passes_on_a_healthy_store(shop, capsys):
    client = make_client(shop)
    shop.script = [SHOP_OK]
    assert check_store.run_checks(client, ShopifyCommerceAdapter(client), "shoes") is True
    out = capsys.readouterr().out
    assert "Agentic Dev" in out and "INR" in out and "FlexiSlip Slip-on Shoes" in out
    assert "stock levels readable: yes" in out
    assert TOKEN not in out


def test_the_check_reports_an_empty_store_with_a_hint(shop, capsys):
    shop.search_results = lambda text: []
    client = make_client(shop)
    shop.script = [SHOP_OK]
    assert check_store.run_checks(client, ShopifyCommerceAdapter(client), None) is False
    assert "no products are visible" in capsys.readouterr().out


def test_the_check_shows_shopifys_own_message_when_the_shop_cannot_be_reached(shop, capsys):
    client = make_client(shop)
    shop.script = [graphql(None, errors=[{"message": "Online Store channel is locked.", "extensions": {"code": "BAD_REQUEST"}}], status=400)]
    assert check_store.run_checks(client, ShopifyCommerceAdapter(client), None) is False
    out = capsys.readouterr().out
    assert "Online Store channel is locked." in out and "Hint" in out
    assert TOKEN not in out


def test_the_check_script_refuses_without_an_encryption_key(capsys):
    assert check_store.main([]) == 2
    assert "TOKEN_ENCRYPTION_KEY is not set" in capsys.readouterr().out
