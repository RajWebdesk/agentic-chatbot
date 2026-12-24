"""Dashboard login: checking the sign-in token from Supabase Auth and finding our own user (Phase 7; decisions D-082, D-096).

Supabase does sign-up, sign-in and password handling. This module VERIFIES the access token it gave the browser: the
signature (against Supabase's public keys), the expiry, the issuer and the audience. Verifying needs no secret. A valid
token names a Supabase user; `user_for_claims` maps it to our own `users` row, whose id is what `project_members` uses.
Nothing here decides what the person may do: that is `app/access.py`.

The token does NOT say whether the email address was proven, and the token's `user_metadata` can be edited by the user, so
neither is trusted for that. When an email is about to matter (accepting an invitation) `email_is_confirmed` asks Supabase
for the sign-in identities and accepts only a trusted provider (Google) that reports this very address as verified.

Every failure answers 401 ("sign in again") except two honest 503s: sign-in is not configured here, or the keys cannot be
fetched. Neither ever lets a request through.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import httpx2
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
ALGORITHMS = ["ES256", "RS256"]  # public-key signatures only; never what the token header asks for, never a shared secret
AUDIENCE = "authenticated"  # Supabase's audience and role for a signed-in person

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
    providers: frozenset[str] = frozenset()  # how this account can sign in, as recorded by Supabase (not user-editable)

    @property
    def has_trusted_provider(self) -> bool:
        return bool(self.providers & set(settings.auth_trusted_email_providers))


def _issuer() -> str:
    base = (settings.supabase_url or "").strip().rstrip("/")
    if not base.startswith(("https://", "http://localhost", "http://127.0.0.1")):
        raise AuthError(NOT_CONFIGURED, 503)
    return f"{base}/auth/v1"


def _signing_key(token: str, issuer: str) -> object:
    """The public key that signed `token`. Separate function so tests can stand in for Supabase's key server."""
    url = f"{issuer}/.well-known/jwks.json"
    client = _key_clients.get(url)
    if client is None:
        client = _key_clients[url] = PyJWKClient(url, cache_keys=True, lifespan=600, timeout=5)
    try:
        return client.get_signing_key_from_jwt(token).key
    except jwt.PyJWKClientConnectionError as exc:
        logger.warning("could not fetch the sign-in keys: %s", exc)
        raise AuthError(KEYS_UNAVAILABLE, 503) from exc
    except jwt.PyJWTError as exc:  # unknown key id, malformed header, a project still on the old shared secret ...
        raise AuthError(SIGN_IN_AGAIN) from exc


def verify_token(token: str | None) -> Claims:
    """The person a Supabase access token belongs to, or AuthError."""
    issuer = _issuer()  # not configured: 503 for everyone, before looking at the token
    if not token or len(token) > MAX_TOKEN_CHARS:
        raise AuthError(SIGN_IN_AGAIN)
    key = _signing_key(token, issuer)
    try:
        payload = jwt.decode(
            token,
            key,
            algorithms=ALGORITHMS,
            issuer=issuer,
            audience=AUDIENCE,
            leeway=5,
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
        )
    except (jwt.PyJWTError, TypeError, ValueError) as exc:  # the last two: a header naming the wrong kind of key
        raise AuthError(SIGN_IN_AGAIN) from exc
    # Only a signed-in person: not the public key, the service key or an anonymous visitor.
    if payload.get("role") != AUDIENCE or payload.get("is_anonymous") is True:
        raise AuthError(SIGN_IN_AGAIN)
    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject or len(subject) > 100:
        raise AuthError(SIGN_IN_AGAIN)
    email = payload.get("email")
    app_metadata = payload.get("app_metadata")
    providers = app_metadata.get("providers") if isinstance(app_metadata, dict) else None
    return Claims(
        auth_user_id=subject,
        email=email.strip()[:320] if isinstance(email, str) and email.strip() else None,
        providers=frozenset(p for p in providers if isinstance(p, str)) if isinstance(providers, list) else frozenset(),
    )


def _fetch_account(token: str, issuer: str) -> dict:
    """Supabase's own record of the signed-in person. Separate function so tests can stand in for it."""
    response = httpx2.get(
        f"{issuer}/user",
        headers={"apikey": settings.supabase_publishable_key or "", "Authorization": f"Bearer {token}"},
        timeout=5.0,
    )
    response.raise_for_status()
    return response.json()


def email_is_confirmed(token: str, claims: Claims) -> bool:
    """Whether a trusted provider has proven that this person owns `claims.email`. Any doubt, or any failure, is a no."""
    if not claims.email or not claims.has_trusted_provider:
        return False
    try:
        account = _fetch_account(token, _issuer())
    except (AuthError, httpx2.HTTPError, ValueError) as exc:
        logger.warning("could not check the sign-in identity: %s", type(exc).__name__)
        return False
    if not isinstance(account, dict) or account.get("id") != claims.auth_user_id:
        return False
    wanted = claims.email.lower()
    for identity in account.get("identities") or []:
        if not isinstance(identity, dict) or identity.get("provider") not in settings.auth_trusted_email_providers:
            continue
        data = identity.get("identity_data")
        if (
            isinstance(data, dict)
            and data.get("email_verified") in (True, "true")
            and str(data.get("email", "")).strip().lower() == wanted
        ):
            return True
    return False


def user_for_claims(db: Session, claims: Claims) -> User:
    """Our user row for this Supabase user: created at the first sign-in, email and last login kept up to date."""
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
