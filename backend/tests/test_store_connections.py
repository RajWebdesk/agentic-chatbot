"""Saving and loading store connections (real PostgreSQL, rolled back after each test)."""

import logging
import uuid
from collections.abc import Iterator

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import engine
from app.models import DEFAULT_PROJECT_ID, Project, StoreConnection
from app.security.crypto import SecretsError, TokenCipher
from app.stores.connections import (
    StoreAlreadyConnectedError,
    StoreConnectionError,
    StoreCredentials,
    check_token,
    disable_store_connection,
    load_store_credentials,
    normalise_shop_domain,
    save_store_connection,
)

TOKEN = "shpat_TEST_not_a_real_token_1234567890"
SHOP = "my-shop.myshopify.com"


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


def new_project(db: Session, name: str = "Another business") -> uuid.UUID:
    project = Project(name=name)
    db.add(project)
    db.flush()
    return project.id


def connect(db, cipher, project=DEFAULT_PROJECT_ID, shop=SHOP, token=TOKEN, platform="shopify"):
    return save_store_connection(
        db, cipher, project_id=project, platform=platform,
        shop_domain=shop, token_kind="storefront_private", token=token,
    )


def existing_connection_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(StoreConnection))


def test_a_connection_saves_and_loads_with_the_token_intact(db, cipher):
    connect(db, cipher)
    credentials = load_store_credentials(db, cipher, project_id=DEFAULT_PROJECT_ID)
    assert credentials == StoreCredentials(DEFAULT_PROJECT_ID, "shopify", SHOP, "storefront_private", TOKEN)


def test_the_database_row_never_holds_the_plain_token(db, cipher):
    connect(db, cipher)
    row = db.scalars(select(StoreConnection).where(StoreConnection.project_id == DEFAULT_PROJECT_ID)).one()
    assert TOKEN not in row.encrypted_token and "shpat" not in row.encrypted_token
    # and not hidden anywhere else in the row either
    raw = db.execute(
        text("SELECT row_to_json(t)::text FROM store_connections t WHERE project_id = :p"),
        {"p": DEFAULT_PROJECT_ID},
    ).scalar()
    assert TOKEN not in raw


def test_saving_returns_an_id_not_the_token(db, cipher):
    result = connect(db, cipher)
    assert isinstance(result, uuid.UUID)


def test_reconnecting_replaces_the_old_connection(db, cipher):
    first = connect(db, cipher, shop="old-shop.myshopify.com", token="shpat_old_token_value_000000")
    second = connect(db, cipher, shop="new-shop.myshopify.com", token="shpat_new_token_value_111111")
    assert first == second  # same row, updated
    credentials = load_store_credentials(db, cipher, project_id=DEFAULT_PROJECT_ID)
    assert (credentials.shop_domain, credentials.token) == ("new-shop.myshopify.com", "shpat_new_token_value_111111")


def test_a_project_without_a_connection_gets_none(db, cipher):
    assert load_store_credentials(db, cipher, project_id=new_project(db)) is None


def test_one_project_can_never_load_anothers_credentials(db, cipher):
    other = new_project(db)
    connect(db, cipher, project=DEFAULT_PROJECT_ID, shop="shop-a.myshopify.com", token="shpat_token_for_a_000000")
    connect(db, cipher, project=other, shop="shop-b.myshopify.com", token="shpat_token_for_b_111111")
    a = load_store_credentials(db, cipher, project_id=DEFAULT_PROJECT_ID)
    b = load_store_credentials(db, cipher, project_id=other)
    assert (a.shop_domain, a.token) == ("shop-a.myshopify.com", "shpat_token_for_a_000000")
    assert (b.shop_domain, b.token) == ("shop-b.myshopify.com", "shpat_token_for_b_111111")


def test_the_same_shop_cannot_serve_two_projects(db, cipher):
    other = new_project(db)
    connect(db, cipher, project=DEFAULT_PROJECT_ID)
    with pytest.raises(StoreAlreadyConnectedError):
        connect(db, cipher, project=other)  # same SHOP


def test_a_disabled_connection_is_not_returned(db, cipher):
    connect(db, cipher)
    assert disable_store_connection(db, project_id=DEFAULT_PROJECT_ID) is True
    assert load_store_credentials(db, cipher, project_id=DEFAULT_PROJECT_ID) is None
    connect(db, cipher)  # connecting again switches it back on
    assert load_store_credentials(db, cipher, project_id=DEFAULT_PROJECT_ID) is not None


def test_disabling_when_nothing_is_connected(db):
    assert disable_store_connection(db, project_id=new_project(db)) is False


def test_swapping_sealed_tokens_between_rows_is_detected(db, cipher):
    """An attacker with database access copies project A's sealed token into project B's row."""
    other = new_project(db)
    connect(db, cipher, project=DEFAULT_PROJECT_ID, shop="shop-a.myshopify.com", token="shpat_token_for_a_000000")
    connect(db, cipher, project=other, shop="shop-b.myshopify.com", token="shpat_token_for_b_111111")
    row_a = db.scalars(select(StoreConnection).where(StoreConnection.project_id == DEFAULT_PROJECT_ID)).one()
    row_b = db.scalars(select(StoreConnection).where(StoreConnection.project_id == other)).one()
    row_b.encrypted_token = row_a.encrypted_token
    db.flush()

    with pytest.raises(SecretsError):
        load_store_credentials(db, cipher, project_id=other)  # B must NOT receive A's token


def test_loading_with_a_different_key_fails_safely(db, cipher):
    connect(db, cipher)
    with pytest.raises(SecretsError):
        load_store_credentials(db, TokenCipher(Fernet.generate_key().decode()), project_id=DEFAULT_PROJECT_ID)


def test_credentials_hide_the_token_in_repr_and_logs(db, cipher, caplog):
    with caplog.at_level(logging.DEBUG):
        connect(db, cipher)
        credentials = load_store_credentials(db, cipher, project_id=DEFAULT_PROJECT_ID)
    assert TOKEN not in repr(credentials) and TOKEN not in str(credentials)
    assert TOKEN not in caplog.text


# --- addresses ---


@pytest.mark.parametrize(
    ("given", "expected"),
    [("my-shop.myshopify.com", "my-shop.myshopify.com"), ("  My-Shop.MyShopify.com ", "my-shop.myshopify.com"),
     ("a1.myshopify.com", "a1.myshopify.com"), ("9shop.myshopify.com", "9shop.myshopify.com"),
     ("my-shop.myshopify.com\n", "my-shop.myshopify.com")],  # a trailing line break from pasting is trimmed
)
def test_good_shop_addresses_are_normalised(given, expected):
    assert normalise_shop_domain("shopify", given) == expected


@pytest.mark.parametrize(
    "bad",
    ["evil.com", "x.myshopify.com.evil.com", "https://x.myshopify.com", "x.myshopify.com/admin", "x.myshopify.com:8080",
     "-x.myshopify.com", "x y.myshopify.com", "myshopify.com", ".myshopify.com", "x@evil.com#.myshopify.com",
     "x\n.myshopify.com", "x.myshopify.com\n.evil.com", "", "x.myshopify.com?a=b", "x_y.myshopify.com", "х.myshopify.com", "a" * 300 + ".myshopify.com"],
)
def test_bad_shop_addresses_are_refused(bad):
    with pytest.raises(StoreConnectionError):
        normalise_shop_domain("shopify", bad)


def test_an_unknown_platform_is_refused():
    with pytest.raises(StoreConnectionError):
        normalise_shop_domain("woocommerce", SHOP)


def test_a_bad_address_saves_nothing(db, cipher):
    before = existing_connection_count(db)
    with pytest.raises(StoreConnectionError):
        connect(db, cipher, shop="evil.com")
    assert existing_connection_count(db) == before


# --- tokens ---


@pytest.mark.parametrize("bad", ["", " ", "has space", "new\nline", "tab\there", "a" * 513, "café", "nul\x00byte"])
def test_a_mis_pasted_token_is_refused(bad):
    with pytest.raises(StoreConnectionError):
        check_token(bad)


def test_a_bad_token_saves_nothing(db, cipher):
    before = existing_connection_count(db)
    with pytest.raises(StoreConnectionError):
        connect(db, cipher, token="two words")
    assert existing_connection_count(db) == before


# --- the database refuses bad rows even if the application is bypassed ---


def raw_insert(db: Session, **overrides):
    values = dict(project_id=DEFAULT_PROJECT_ID, platform="shopify", shop_domain=SHOP,
                  token_kind="storefront_private", encrypted_token="x", status="active", key_version=1)
    values.update(overrides)
    db.add(StoreConnection(**values))
    db.flush()


@pytest.mark.parametrize(
    "override",
    [{"shop_domain": "evil.com"}, {"shop_domain": "x.myshopify.com.evil.com"}, {"shop_domain": "X.myshopify.com"},
     {"platform": "woocommerce"}, {"status": "banana"}, {"key_version": 0}],
)
def test_the_database_refuses_bad_values(db, override):
    with pytest.raises(IntegrityError):
        raw_insert(db, **override)


def test_the_database_enforces_one_store_per_project(db):
    raw_insert(db)
    with pytest.raises(IntegrityError):
        raw_insert(db, shop_domain="second.myshopify.com")
