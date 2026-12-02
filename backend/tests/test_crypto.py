"""Encrypting store tokens (no database needed)."""

import logging
import uuid

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr

from app.config import settings
from app.security.crypto import SecretsError, TokenCipher, get_token_cipher

TOKEN = "shpat_TEST_not_a_real_token_1234567890"
PROJECT_A = uuid.UUID("00000000-0000-0000-0000-00000000000a")
PROJECT_B = uuid.UUID("00000000-0000-0000-0000-00000000000b")
SHOP = "my-shop.myshopify.com"


@pytest.fixture
def cipher() -> TokenCipher:
    return TokenCipher(Fernet.generate_key().decode())


def seal(cipher, token=TOKEN, project=PROJECT_A, platform="shopify", shop=SHOP) -> str:
    return cipher.encrypt(token, project_id=project, platform=platform, shop_domain=shop)


def open_(cipher, sealed, project=PROJECT_A, platform="shopify", shop=SHOP) -> str:
    return cipher.decrypt(sealed, project_id=project, platform=platform, shop_domain=shop)


def test_a_token_round_trips(cipher):
    assert open_(cipher, seal(cipher)) == TOKEN


def test_the_sealed_text_does_not_reveal_the_token_or_its_context(cipher):
    sealed = seal(cipher)
    assert TOKEN not in sealed and "shpat" not in sealed
    assert SHOP not in sealed and str(PROJECT_A) not in sealed


def test_sealing_the_same_token_twice_gives_different_text(cipher):
    assert seal(cipher) != seal(cipher)  # random each time, so equal tokens cannot be spotted


def test_unicode_and_odd_tokens_round_trip(cipher):
    odd = "tokén-₹-नमस्ते"
    assert open_(cipher, seal(cipher, token=odd)) == odd


def test_a_different_key_cannot_open_it(cipher):
    other = TokenCipher(Fernet.generate_key().decode())
    with pytest.raises(SecretsError):
        open_(other, seal(cipher))


@pytest.mark.parametrize("damage", ["flip", "truncate", "garbage", "empty"])
def test_damaged_data_is_refused(cipher, damage):
    sealed = seal(cipher)
    broken = {
        "flip": sealed[:-4] + ("AAAA" if not sealed.endswith("AAAA") else "BBBB"),
        "truncate": sealed[: len(sealed) // 2],
        "garbage": "not-a-sealed-token",
        "empty": "",
    }[damage]
    with pytest.raises(SecretsError):
        open_(cipher, broken)


def test_a_sealed_token_cannot_be_moved_to_another_project(cipher):
    """Someone who can edit the database must not be able to point B at A's store."""
    sealed_for_a = seal(cipher, project=PROJECT_A)
    with pytest.raises(SecretsError, match="does not belong"):
        open_(cipher, sealed_for_a, project=PROJECT_B)


def test_a_sealed_token_cannot_be_moved_to_another_shop_or_platform(cipher):
    sealed = seal(cipher)
    with pytest.raises(SecretsError):
        open_(cipher, sealed, shop="other-shop.myshopify.com")
    with pytest.raises(SecretsError):
        open_(cipher, sealed, platform="magento")


def test_errors_never_contain_the_token_or_the_key(cipher):
    key = Fernet.generate_key().decode()
    other = TokenCipher(key)
    sealed = seal(cipher)
    for action in (lambda: open_(other, sealed), lambda: open_(cipher, sealed, project=PROJECT_B)):
        with pytest.raises(SecretsError) as excinfo:
            action()
        assert TOKEN not in str(excinfo.value) and key not in str(excinfo.value)


@pytest.mark.parametrize("bad_key", ["", "short", "not base64 !!!", "a" * 44, "é" * 44])
def test_an_invalid_key_is_refused_without_showing_it(bad_key):
    with pytest.raises(SecretsError) as excinfo:
        TokenCipher(bad_key)
    assert bad_key not in str(excinfo.value) or bad_key == ""
    assert "make_encryption_key" in str(excinfo.value)  # tells the owner how to fix it


def test_missing_key_gives_a_helpful_error(monkeypatch):
    monkeypatch.setattr(settings, "token_encryption_key", None)
    with pytest.raises(SecretsError, match="TOKEN_ENCRYPTION_KEY is not set"):
        get_token_cipher()


def test_the_cipher_is_built_from_settings(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "token_encryption_key", SecretStr(key))
    cipher = get_token_cipher()
    assert open_(cipher, seal(cipher)) == TOKEN


def test_the_key_is_hidden_when_settings_are_printed(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "token_encryption_key", SecretStr(key))
    assert key not in repr(settings) and key not in str(settings)


def test_nothing_secret_is_logged(cipher, caplog):
    with caplog.at_level(logging.DEBUG):
        sealed = seal(cipher)
        open_(cipher, sealed)
    assert TOKEN not in caplog.text
