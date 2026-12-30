"""A project's store connection from the dashboard (Phase 7, tasks 7.6 and 7.14; replaces `scripts/connect_store` for owners).

    GET    /api/projects/{id}/store     is a store connected? (any member; never shows the token)
    PUT    /api/projects/{id}/store     connect or replace the store (owner or admin)   body: {shop_domain, token}
    DELETE /api/projects/{id}/store     switch the store off (owner or admin)

The token travels from the browser to the backend once, is checked against the store, sealed with the encryption key and saved.
It is never returned, logged or sent to the AI. Nothing is saved if the store refuses the token.
"""

import logging
import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import shopify_identity
from app.access import Permission
from app.config import settings
from app.db import get_db
from app.deps import allowed_in_project, get_current_user_id
from app.models import ShopifyIdentity, StoreConnection
from app.release import ReleasingRoute
from app.security.crypto import SecretsError, get_token_cipher
from app.stores.connections import (
    StoreAlreadyConnectedError,
    StoreConnectionError,
    check_token,
    disable_store_connection,
    save_store_connection,
)
from app.stores.verify import verify_bigcommerce_store, verify_magento_store, verify_shopify_store

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/projects/{project_id}/store", route_class=ReleasingRoute)

NOT_SET_UP = "Store connections are not set up on this server."


class StoreIn(BaseModel):
    """Plain strings on purpose: their checks live in `app/stores/connections.py` and answer with safe messages."""

    model_config = ConfigDict(extra="forbid")

    shop_domain: str  # Shopify: the myshopify.com address. BigCommerce: the store hash. Magento: the public host name.
    token: str
    platform: Literal["shopify", "bigcommerce", "magento"] = "shopify"


class StoreOut(BaseModel):
    connected: bool
    platform: str | None = None
    shop_domain: str | None = None
    status: str | None = None  # "active" or "disabled"
    shop_name: str | None = None  # only known right after connecting
    updated_at: datetime | None = None


class IdentityOut(BaseModel):
    """Recognising signed-in Shopify customers. Never holds the secret."""

    available: bool  # switched on on this server
    enabled: bool = False  # a secret is saved for the connected store
    last_confirmed_at: datetime | None = None  # the last time Shopify sent a request signed with it


class IdentityIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    secret: str  # the Shopify app's client secret


def get_store_verifier():
    """The function that checks an address and token against the real store. Tests replace it."""
    return verify_shopify_store


def get_bigcommerce_verifier():
    """Like `get_store_verifier`, for BigCommerce. Tests replace it."""
    return verify_bigcommerce_store


def get_magento_verifier():
    """Like `get_store_verifier`, for Magento. Tests replace it."""
    return verify_magento_store


def _out(connection: StoreConnection | None, shop_name: str | None = None) -> StoreOut:
    if connection is None:
        return StoreOut(connected=False)
    return StoreOut(
        connected=connection.status == "active",
        platform=connection.platform,
        shop_domain=connection.shop_domain,
        status=connection.status,
        shop_name=shop_name,
        updated_at=connection.updated_at,
    )


def _connection(db: Session, project_id: uuid.UUID) -> StoreConnection | None:
    return db.scalar(select(StoreConnection).where(StoreConnection.project_id == project_id))


@router.get("", response_model=StoreOut)
def read_store(
    project_id: uuid.UUID = Depends(allowed_in_project(Permission.VIEW_PROJECT)), db: Session = Depends(get_db)
) -> StoreOut:
    return _out(_connection(db, project_id))


@router.put("", response_model=StoreOut)
def connect_store(
    body: StoreIn,
    project_id: uuid.UUID = Depends(allowed_in_project(Permission.MANAGE_STORE)),
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
    verify=Depends(get_store_verifier),
    verify_bigcommerce=Depends(get_bigcommerce_verifier),
    verify_magento=Depends(get_magento_verifier),
) -> StoreOut:
    try:
        cipher = get_token_cipher()
    except SecretsError:
        raise HTTPException(status_code=503, detail=NOT_SET_UP) from None
    try:
        token = check_token(body.token.strip())  # before the store is asked: some characters cannot even be sent
        domain = body.shop_domain.strip().lower().removeprefix("https://").rstrip("/")
        big = body.platform == "bigcommerce"
        domain = body.shop_domain.strip().lower() if big else domain
        verifier = {"bigcommerce": verify_bigcommerce, "magento": verify_magento}.get(body.platform, verify)
        db.rollback()  # no connection is held while the store is asked
        shop_name = verifier(project_id, domain, token)  # nothing is saved unless the store accepts the token
        save_store_connection(
            db, cipher, project_id=project_id, platform=body.platform, shop_domain=domain,
            token_kind={"shopify": "storefront_private"}.get(body.platform, "api_account" if big else "integration_token"), token=token,
        )
    except StoreAlreadyConnectedError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(error)) from None
    except StoreConnectionError as error:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(error)) from None
    db.commit()
    logger.info("store connected from the dashboard (project=%s, by=%s)", project_id, user_id)
    return _out(_connection(db, project_id), shop_name)


@router.delete("", status_code=204)
def disconnect_store(
    project_id: uuid.UUID = Depends(allowed_in_project(Permission.MANAGE_STORE)),
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
) -> Response:
    if not disable_store_connection(db, project_id=project_id):
        raise HTTPException(status_code=404, detail="This project has no store connection.")
    db.commit()
    logger.info("store disconnected from the dashboard (project=%s, by=%s)", project_id, user_id)
    return Response(status_code=204)


# ---------------------------------------------------------------- signed-in Shopify customers (D-106)


def _identity(db: Session, project_id: uuid.UUID) -> IdentityOut:
    if not settings.shopify_identity_enabled:
        return IdentityOut(available=False)
    connection = _connection(db, project_id)
    row = db.get(ShopifyIdentity, project_id)
    if row is None or connection is None or connection.status != "active" or connection.platform != "shopify":
        return IdentityOut(available=True)
    return IdentityOut(available=True, enabled=True, last_confirmed_at=row.last_seen_at)


@router.get("/identity", response_model=IdentityOut)
def read_identity(
    project_id: uuid.UUID = Depends(allowed_in_project(Permission.VIEW_PROJECT)), db: Session = Depends(get_db)
) -> IdentityOut:
    return _identity(db, project_id)


@router.put("/identity", response_model=IdentityOut)
def save_identity(
    body: IdentityIn,
    project_id: uuid.UUID = Depends(allowed_in_project(Permission.MANAGE_STORE)),
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
) -> IdentityOut:
    if not settings.shopify_identity_enabled:
        raise HTTPException(status_code=404, detail="Recognising signed-in customers is not switched on on this server.")
    try:
        cipher = get_token_cipher()
    except SecretsError:
        raise HTTPException(status_code=503, detail=NOT_SET_UP) from None
    try:
        shopify_identity.save_secret(db, cipher, project_id=project_id, secret=body.secret)
    except StoreConnectionError as error:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(error)) from None
    db.commit()
    logger.info("signed-in customers switched on (project=%s, by=%s)", project_id, user_id)
    return _identity(db, project_id)


@router.delete("/identity", status_code=204)
def remove_identity(
    project_id: uuid.UUID = Depends(allowed_in_project(Permission.MANAGE_STORE)),
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
) -> Response:
    if not settings.shopify_identity_enabled or not shopify_identity.remove_secret(db, project_id):
        raise HTTPException(status_code=404, detail="Recognising signed-in customers is not switched on.")
    db.commit()
    logger.info("signed-in customers switched off (project=%s, by=%s)", project_id, user_id)
    return Response(status_code=204)
