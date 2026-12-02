"""Encrypting store credentials so the database never holds a usable token.

A stored token is sealed with Fernet (authenticated encryption: it cannot be read or
altered without the key). The key lives only in the TOKEN_ENCRYPTION_KEY setting (an ignored
`.env` file in development, a secret manager in production), never in the database or in Git.

Binding: the token is sealed together with the project, platform and shop it belongs to, and
all three are checked when it is opened. So even someone able to edit the database cannot
copy project A's sealed token into project B's row and make B's chatbot use A's store: opening
it fails. Nothing here ever logs or returns the key or a token in an error message.
"""

import json
import uuid

from cryptography.fernet import Fernet, InvalidToken

from app.config import settings

ENVELOPE_VERSION = 1
CURRENT_KEY_VERSION = 1


class SecretsError(Exception):
    """Credentials could not be sealed or opened. Messages are safe to log and show."""


class TokenCipher:
    def __init__(self, key: str) -> None:
        try:
            self._fernet = Fernet(key.encode("ascii"))
        except (ValueError, TypeError, UnicodeEncodeError) as exc:
            # Never include the key in the message.
            raise SecretsError(
                "TOKEN_ENCRYPTION_KEY is not a valid key. Create one with: "
                "uv run python -m scripts.make_encryption_key --write"
            ) from exc
        self.key_version = CURRENT_KEY_VERSION

    @staticmethod
    def _context(project_id: uuid.UUID, platform: str, shop_domain: str) -> dict[str, str]:
        return {"p": str(project_id), "s": platform, "d": shop_domain}

    def encrypt(self, token: str, *, project_id: uuid.UUID, platform: str, shop_domain: str) -> str:
        envelope = {"v": ENVELOPE_VERSION, **self._context(project_id, platform, shop_domain), "t": token}
        return self._fernet.encrypt(json.dumps(envelope).encode("utf-8")).decode("ascii")

    def decrypt(self, sealed: str, *, project_id: uuid.UUID, platform: str, shop_domain: str) -> str:
        try:
            envelope = json.loads(self._fernet.decrypt(sealed.encode("ascii")))
        except (InvalidToken, ValueError, UnicodeError) as exc:
            raise SecretsError("The stored credential could not be opened (wrong key or damaged data).") from exc
        expected = self._context(project_id, platform, shop_domain)
        if (
            not isinstance(envelope, dict)
            or envelope.get("v") != ENVELOPE_VERSION
            or any(envelope.get(k) != v for k, v in expected.items())
            or not isinstance(envelope.get("t"), str)
        ):
            raise SecretsError("The stored credential does not belong to this project and store.")
        return envelope["t"]


def get_token_cipher() -> TokenCipher:
    """The cipher built from settings. Raises SecretsError if no usable key is configured."""
    key = settings.token_encryption_key.get_secret_value() if settings.token_encryption_key else ""
    if not key:
        raise SecretsError(
            "TOKEN_ENCRYPTION_KEY is not set. Create one with: "
            "uv run python -m scripts.make_encryption_key --write"
        )
    return TokenCipher(key)
