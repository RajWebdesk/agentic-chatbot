"""The store connection and key creation scripts (no real database or .env is touched)."""

import tempfile
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from sqlalchemy.orm import Session

from app.db import engine
from app.models import DEFAULT_PROJECT_ID
from app.security.crypto import TokenCipher
from scripts import connect_store, make_encryption_key

TOKEN = "shpat_TEST_not_a_real_token_1234567890"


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
