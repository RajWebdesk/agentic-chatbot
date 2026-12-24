"""Dashboard login: checking the sign-in token from Neon Auth and finding our own user (Phase 7; decisions D-082, D-097).

Neon Auth (a hosted Better Auth) does sign-up and sign-in. This module VERIFIES the access token it gave the browser: the
signature (EdDSA, against the project's public keys), the expiry, the issuer and the audience. Verifying needs no secret.
A valid token names a Neon Auth user; `user_for_claims` maps it to our own `users` row, whose id is what `project_members`
uses. Nothing here decides what the person may do: that is `app/access.py`.

An email address matters in one place, accepting an invitation, and there `email_is_confirmed` wants both: the token says
the address is verified, AND this account signs in only through a trusted provider (Google). The second check reads Neon
Auth's own table in the same database. It closes a known trap: someone registers another person's address with a password,
and the real owner's later Google sign-in attaches to that account.

Every failure answers 401 ("sign in again") except two honest 503s: sign-in is not configured here, or the keys cannot be
fetched. Neither ever lets a request through.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import jwt
from jwt import PyJWKClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import settings
from app.models import User

logger = logging.getLogger(__name__)

SIGN_IN_AGAIN = "Please sign in again."
NOT_CONFIGURED = "Sign-in is not set up on this server."
KEYS_UNAVAILABLE = "Sign-in is temporarily unavailable. Try again in a moment."
LOGIN_TOUCH_EVERY = timedelta(hours=1)  # last_login_at is rewritten at most this often
MAX_TOKEN_CHARS = 8000
ALGORITHMS = ["EdDSA"]  # Neon Auth signs with Ed25519; never what the token header asks for, never a shared secret
SIGNED_IN_ROLE = "authenticated"

_key_clients: dict[str, PyJWKClient] = {}  # one per keys address; PyJWKClient keeps the keys for ten minutes


class AuthError(Exception):
    """Sign-in problem. `message` is safe to show; `status` is the HTTP status."""

    def __init__(self, message: str, status: int = 401) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass(frozen=True)
class Claims:
    auth_user_id: str
    email: str | None
    email_verified: bool = False  # only an explicit true counts


def _auth_address() -> tuple[str, str]:
    """The sign-in service's address and its origin (which is the token's issuer and audience)."""
    base = (settings.neon_auth_url or "").strip().rstrip("/")
    if not base.startswith(("https://", "http://localhost", "http://127.0.0.1")):
        raise AuthError(NOT_CONFIGURED, 503)
    parsed = urlparse(base)
    return base, f"{parsed.scheme}://{parsed.netloc}"


def _signing_key(token: str, base: str) -> object:
    """The public key that signed `token`. Separate function so tests can stand in for Neon Auth's key server."""
    url = f"{base}/.well-known/jwks.json"
    client = _key_clients.get(url)
    if client is None:
        client = _key_clients[url] = PyJWKClient(url, cache_keys=True, lifespan=600, timeout=5)
    try:
        return client.get_signing_key_from_jwt(token).key
    except jwt.PyJWKClientConnectionError as exc:
        logger.warning("could not fetch the sign-in keys: %s", exc)
        raise AuthError(KEYS_UNAVAILABLE, 503) from exc
    except jwt.PyJWTError as exc:  # unknown key id, malformed header ...
        raise AuthError(SIGN_IN_AGAIN) from exc


def verify_token(token: str | None) -> Claims:
    """The person a Neon Auth access token belongs to, or AuthError."""
    base, origin = _auth_address()  # not configured: 503 for everyone, before looking at the token
    if not token or len(token) > MAX_TOKEN_CHARS:
        raise AuthError(SIGN_IN_AGAIN)
    key = _signing_key(token, base)
    try:
        payload = jwt.decode(
            token,
            key,
            algorithms=ALGORITHMS,
            issuer=origin,
            audience=origin,
            leeway=5,
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
        )
    except (jwt.PyJWTError, TypeError, ValueError) as exc:  # the last two: a header naming the wrong kind of key
        raise AuthError(SIGN_IN_AGAIN) from exc
    # Only a signed-in person: not an anonymous visitor and not a banned account.
    if payload.get("role") != SIGNED_IN_ROLE or payload.get("banned") is True:
        raise AuthError(SIGN_IN_AGAIN)
    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject or len(subject) > 100:
        raise AuthError(SIGN_IN_AGAIN)
    email = payload.get("email")
    return Claims(
        auth_user_id=subject,
        email=email.strip()[:320] if isinstance(email, str) and email.strip() else None,
        email_verified=payload.get("emailVerified") is True,
    )


def _sign_in_methods(db: Session, auth_user_id: str) -> set[str]:
    """How this account can sign in, from Neon Auth's own table (the live setup grants these two columns only)."""
    with db.begin_nested():  # a missing table or permission must not spoil the request's transaction
        rows = db.execute(
            text('SELECT "providerId" FROM neon_auth.account WHERE "userId"::text = :id'), {"id": auth_user_id}
        ).scalars()
        return set(rows)


def email_is_confirmed(db: Session, claims: Claims) -> bool:
    """Whether this person has proven they own `claims.email`. Any doubt, or any failure, is a no."""
    if not claims.email or not claims.email_verified:
        return False
    try:
        methods = _sign_in_methods(db, claims.auth_user_id)
    except SQLAlchemyError as exc:
        logger.warning("could not check how this account signs in: %s", type(exc).__name__)
        return False
    return bool(methods) and methods <= set(settings.auth_trusted_email_providers)


def user_for_claims(db: Session, claims: Claims) -> User:
    """Our user row for this Neon Auth user: created at the first sign-in, email and last login kept up to date."""
    user = db.scalar(select(User).where(User.auth_user_id == claims.auth_user_id))
    if user is None:
        user = User(auth_user_id=claims.auth_user_id, email=claims.email)
        db.add(user)
        try:
            db.flush()
        except IntegrityError:  # the same person's first two requests arrived together: the other one won
            db.rollback()
            user = db.scalar(select(User).where(User.auth_user_id == claims.auth_user_id))
            if user is None:
                raise AuthError(KEYS_UNAVAILABLE, 503) from None
        db.commit()
        return user
    now = datetime.now(timezone.utc)
    changed = False
    if claims.email and claims.email != user.email:
        user.email, changed = claims.email, True
    if now - user.last_login_at >= LOGIN_TOUCH_EVERY:
        user.last_login_at, changed = now, True
    if changed:
        db.commit()
    return user
