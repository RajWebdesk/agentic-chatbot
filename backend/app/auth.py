"""Dashboard login: checking Clerk's session token and finding our own user (Phase 7, task 7.1; decision D-082).

Clerk does sign-up, sign-in, password reset and MFA. This module only VERIFIES the token Clerk gave the browser:
the signature (against Clerk's public keys), the expiry, the issuer and the website that asked for it. Verifying needs
no secret. A valid token names a Clerk user; `user_for_claims` maps it to our own `users` row, whose id is what
`project_members` uses. Nothing here decides what the person may do: that is `app/access.py`.

Every failure answers 401 ("sign in again") except two honest 503s: Clerk is not configured here, or its keys cannot be
fetched. Neither ever lets a request through.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt
from jwt import PyJWKClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models import User

logger = logging.getLogger(__name__)

SIGN_IN_AGAIN = "Please sign in again."
NOT_CONFIGURED = "Sign-in is not set up on this server."
KEYS_UNAVAILABLE = "Sign-in is temporarily unavailable. Try again in a moment."
LOGIN_TOUCH_EVERY = timedelta(hours=1)  # last_login_at is rewritten at most this often
MAX_TOKEN_CHARS = 8000

_key_clients: dict[str, PyJWKClient] = {}  # one per keys address; PyJWKClient keeps the keys for ten minutes


class AuthError(Exception):
    """Sign-in problem. `message` is safe to show; `status` is the HTTP status."""

    def __init__(self, message: str, status: int = 401) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass(frozen=True)
class Claims:
    clerk_user_id: str
    email: str | None
    email_verified: bool = False  # only an explicit true from Clerk counts


def _issuer() -> str:
    issuer = (settings.clerk_issuer or "").strip().rstrip("/")
    if not issuer.startswith("https://") and not issuer.startswith("http://localhost"):
        raise AuthError(NOT_CONFIGURED, 503)
    return issuer


def _signing_key(token: str, issuer: str) -> object:
    """The public key that signed `token`. Separate function so tests can stand in for Clerk's key server."""
    url = (settings.clerk_jwks_url or f"{issuer}/.well-known/jwks.json").strip()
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
    """The person a Clerk session token belongs to, or AuthError."""
    issuer = _issuer()  # not configured: 503 for everyone, before looking at the token
    if not token or len(token) > MAX_TOKEN_CHARS:
        raise AuthError(SIGN_IN_AGAIN)
    key = _signing_key(token, issuer)
    try:
        payload = jwt.decode(
            token,
            key,
            algorithms=["RS256"],  # never what the token header asks for
            issuer=issuer,
            leeway=5,
            options={"require": ["exp", "iat", "sub", "iss"], "verify_aud": False},
        )
    except jwt.PyJWTError as exc:
        raise AuthError(SIGN_IN_AGAIN) from exc
    allowed = settings.clerk_authorized_parties or settings.cors_origins
    azp = payload.get("azp")
    if azp is not None and azp not in allowed:  # the token was made for another website
        raise AuthError(SIGN_IN_AGAIN)
    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject or len(subject) > 100:
        raise AuthError(SIGN_IN_AGAIN)
    email = payload.get("email")
    verified = payload.get("email_verified") in (True, "true")
    return Claims(
        clerk_user_id=subject,
        email=email.strip()[:320] if isinstance(email, str) and email.strip() else None,
        email_verified=verified,
    )


def user_for_claims(db: Session, claims: Claims) -> User:
    """Our user row for this Clerk user: created at the first sign-in, email and last login kept up to date."""
    user = db.scalar(select(User).where(User.clerk_user_id == claims.clerk_user_id))
    if user is None:
        user = User(clerk_user_id=claims.clerk_user_id, email=claims.email)
        db.add(user)
        try:
            db.flush()
        except IntegrityError:  # the same person's first two requests arrived together: the other one won
            db.rollback()
            user = db.scalar(select(User).where(User.clerk_user_id == claims.clerk_user_id))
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
