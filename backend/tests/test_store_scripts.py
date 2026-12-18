"""The store connection and key creation scripts (no real database or .env is touched)."""

import tempfile
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.db import engine
from app.models import StoreConnection, DEFAULT_PROJECT_ID
from app.security.crypto import TokenCipher
from scripts import connect_store, make_encryption_key

TOKEN = "shpat_TEST_not_a_real_token_1234567890"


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


# --- connect_store ---


def test_connect_then_status_then_disconnect(db, cipher):
    message = connect_store.connect(db, cipher, project_id=DEFAULT_PROJECT_ID, domain="  My-Shop.myshopify.com ", token=TOKEN)
    assert "my-shop.myshopify.com" in message and TOKEN not in message

    shown = connect_store.status(db, cipher, project_id=DEFAULT_PROJECT_ID)
    assert "my-shop.myshopify.com" in shown and "opens correctly" in shown
    assert TOKEN not in shown and "shpat" not in shown  # only the length is shown

    assert "disabled" in connect_store.disconnect(db, project_id=DEFAULT_PROJECT_ID)
    assert "no active store connection" in connect_store.status(db, cipher, project_id=DEFAULT_PROJECT_ID)


def test_status_for_an_unconnected_project(db, cipher):
    assert "no active store connection" in connect_store.status(db, cipher, project_id=uuid.uuid4())


def test_the_script_refuses_to_run_without_an_encryption_key(capsys):
    assert connect_store.main(["--status"]) == 2  # tests run with no key configured
    out = capsys.readouterr().out
    assert "TOKEN_ENCRYPTION_KEY is not set" in out


def test_the_script_shows_help_when_given_nothing(capsys):
    assert connect_store.main([]) == 2
    assert "--domain" in capsys.readouterr().out


# --- make_encryption_key ---


def test_a_key_is_written_without_being_shown_and_is_valid(capsys):
    with tempfile.TemporaryDirectory() as folder:
        env_file = Path(folder) / ".env"
        env_file.write_text("AI_PROVIDER=gemini\nGEMINI_API_KEY=abc", encoding="utf-8")  # no trailing newline
        assert make_encryption_key.write_key(env_file) is True
        content = env_file.read_text(encoding="utf-8")

    lines = {line.split("=", 1)[0]: line.split("=", 1)[1] for line in content.splitlines() if "=" in line}
    assert lines["AI_PROVIDER"] == "gemini" and lines["GEMINI_API_KEY"] == "abc"  # nothing else damaged
    TokenCipher(lines["TOKEN_ENCRYPTION_KEY"])  # a real, valid key
    assert capsys.readouterr().out == ""  # write_key itself prints nothing


def test_an_existing_key_is_never_replaced():
    with tempfile.TemporaryDirectory() as folder:
        env_file = Path(folder) / ".env"
        env_file.write_text("TOKEN_ENCRYPTION_KEY=already-here\n", encoding="utf-8")
        assert make_encryption_key.write_key(env_file) is False
        assert env_file.read_text(encoding="utf-8") == "TOKEN_ENCRYPTION_KEY=already-here\n"


def test_a_blank_key_line_is_filled_in_not_treated_as_set():
    assert make_encryption_key.has_key("TOKEN_ENCRYPTION_KEY=\n") is False
    assert make_encryption_key.has_key("OTHER=1\nTOKEN_ENCRYPTION_KEY=abc\n") is True


def test_the_key_script_creates_the_file_if_missing():
    with tempfile.TemporaryDirectory() as folder:
        env_file = Path(folder) / ".env"
        assert make_encryption_key.write_key(env_file) is True
        assert "TOKEN_ENCRYPTION_KEY=" in env_file.read_text(encoding="utf-8")


def test_without_write_the_script_only_explains(capsys):
    assert make_encryption_key.main([]) == 0
    assert "--write" in capsys.readouterr().out


# --- reading the Shopify values from the .env file ---


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("https://agentic-chatbot-dev.myshopify.com/", "agentic-chatbot-dev.myshopify.com"),
        ("http://x.myshopify.com", "x.myshopify.com"),
        ("  HTTPS://X.myshopify.com// ", "X.myshopify.com"),
        ("x.myshopify.com", "x.myshopify.com"),
    ],
)
def test_a_pasted_shop_url_is_reduced_to_the_address(typed, expected):
    assert connect_store.clean_domain_input(typed) == expected


@pytest.mark.parametrize("odd", ["evil.com/x", "https://x.myshopify.com/admin", "x.myshopify.com:8080"])
def test_odd_input_is_left_for_the_strict_address_check_to_refuse(odd, db, cipher):
    from app.stores.connections import StoreConnectionError

    cleaned = connect_store.clean_domain_input(odd)
    with pytest.raises(StoreConnectionError):
        connect_store.connect(db, cipher, project_id=DEFAULT_PROJECT_ID, domain=cleaned, token=TOKEN)


def test_values_are_read_from_the_env_file_and_cleaned():
    with tempfile.TemporaryDirectory() as folder:
        env_file = Path(folder) / ".env"
        env_file.write_text(
            f"OTHER=1\nSHOPIFY_STORE_DOMAIN=https://my-shop.myshopify.com/\nSHOPIFY_STOREFRONT_ACCESS_TOKEN={TOKEN}\n",
            encoding="utf-8",
        )
        assert connect_store.read_from_env_file(env_file) == ("my-shop.myshopify.com", TOKEN)


@pytest.mark.parametrize(
    "content",
    ["", "SHOPIFY_STORE_DOMAIN=x.myshopify.com\n", f"SHOPIFY_STOREFRONT_ACCESS_TOKEN={TOKEN}\n",
     "SHOPIFY_STORE_DOMAIN=\nSHOPIFY_STOREFRONT_ACCESS_TOKEN=\n"],
)
def test_missing_values_in_the_env_file_are_refused(content):
    from app.stores.connections import StoreConnectionError

    with tempfile.TemporaryDirectory() as folder:
        env_file = Path(folder) / ".env"
        env_file.write_text(content, encoding="utf-8")
        with pytest.raises(StoreConnectionError):
            connect_store.read_from_env_file(env_file)


def test_a_missing_env_file_is_refused_clearly():
    from app.stores.connections import StoreConnectionError

    with tempfile.TemporaryDirectory() as folder:
        with pytest.raises(StoreConnectionError, match="must both be set"):
            connect_store.read_from_env_file(Path(folder) / "nope.env")


# --- erasing the plain-text token after it was saved encrypted ---


def test_only_the_token_line_is_removed_from_the_env_file():
    with tempfile.TemporaryDirectory() as folder:
        env_file = Path(folder) / ".env"
        env_file.write_text(
            f"AI_PROVIDER=gemini\r\nSHOPIFY_STORE_DOMAIN=x.myshopify.com\r\nSHOPIFY_STOREFRONT_ACCESS_TOKEN={TOKEN}\r\nTOKEN_ENCRYPTION_KEY=abc\r\n",
            encoding="utf-8", newline="",
        )
        assert connect_store.erase_token_from_env_file(env_file) is True
        content = env_file.read_bytes().decode("utf-8")
    assert TOKEN not in content and "SHOPIFY_STOREFRONT_ACCESS_TOKEN" not in content
    assert content == "AI_PROVIDER=gemini\r\nSHOPIFY_STORE_DOMAIN=x.myshopify.com\r\nTOKEN_ENCRYPTION_KEY=abc\r\n"  # nothing else touched, line endings kept


def test_erasing_when_there_is_no_token_line_changes_nothing():
    with tempfile.TemporaryDirectory() as folder:
        env_file = Path(folder) / ".env"
        env_file.write_text("A=1\nB=2\n", encoding="utf-8")
        assert connect_store.erase_token_from_env_file(env_file) is False
        assert env_file.read_text(encoding="utf-8") == "A=1\nB=2\n"
        assert connect_store.erase_token_from_env_file(Path(folder) / "missing.env") is False


# --- other platforms (Phase 9, steps 6 and 7) ---


@pytest.mark.parametrize(
    "platform, typed, stored",
    [("bigcommerce", "  AbC123xyz ", "abc123xyz"), ("magento", " HTTPS://Shop.Example.com/ ", "shop.example.com")],
)
def test_other_platforms_connect_with_their_own_address_and_token_kind(db, cipher, platform, typed, stored):
    cleaned = connect_store.clean_store_input(platform, typed)
    message = connect_store.connect(db, cipher, project_id=DEFAULT_PROJECT_ID, domain=cleaned, token=TOKEN, platform=platform)
    assert stored in message and platform in message and TOKEN not in message
    shown = connect_store.status(db, cipher, project_id=DEFAULT_PROJECT_ID)
    assert stored in shown and f"({platform}," in shown and TOKEN not in shown
    row = db.query(StoreConnection).one()
    assert (row.platform, row.token_kind) == (platform, connect_store.PLATFORMS[platform][0])


@pytest.mark.parametrize("platform, bad", [("bigcommerce", "has space"), ("bigcommerce", "ab"), ("magento", "10.0.0.5"), ("magento", "localhost"), ("magento", "shop.example.com:8443"), ("magento", "shop.example.com/admin")])
def test_an_address_that_is_not_allowed_for_the_platform_is_refused(db, cipher, platform, bad):
    from app.stores.connections import StoreConnectionError

    with pytest.raises(StoreConnectionError):
        connect_store.connect(db, cipher, project_id=DEFAULT_PROJECT_ID, domain=connect_store.clean_store_input(platform, bad), token=TOKEN, platform=platform)
    assert db.query(StoreConnection).count() == 0


@pytest.mark.parametrize("option", [["--from-env"], ["--admin-token"], ["--remove-admin-token"]])
@pytest.mark.parametrize("platform", ["bigcommerce", "magento"])
def test_shopify_only_options_are_refused_for_other_platforms(platform, option, capsys):
    assert connect_store.main(["--platform", platform, *option]) == 2
    assert "Shopify only" in capsys.readouterr().out


def test_status_says_orders_are_covered_by_the_one_token_on_other_platforms(db, cipher, capsys, monkeypatch):
    connect_store.connect(db, cipher, project_id=DEFAULT_PROJECT_ID, domain="abc123xyz", token=TOKEN, platform="bigcommerce")
    monkeypatch.setattr(connect_store, "get_token_cipher", lambda: cipher)

    class Same:
        def __enter__(self):
            return db

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(connect_store, "SessionLocal", lambda: Same())
    assert connect_store.main(["--status"]) == 0
    out = capsys.readouterr().out
    assert "bigcommerce" in out and "Order lookup: ON" in out and TOKEN not in out
