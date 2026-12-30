"""Signed-in Shopify shoppers (D-106; the rules are in app/shopify_identity.py).

    GET  /api/shopify/proxy/{widget_id}/identity   called by SHOPIFY for the store (app proxy), signed with the app's secret
                                                   answer: {"customer": false} or {"customer": true, "proof", "who"}
    POST /api/identity                             called by the widget (session token)   body: {"proof": "..."}

Both answer 404 while SHOPIFY_IDENTITY_ENABLED is off. The store owner sets the app proxy's address to
`<this backend>/api/shopify/proxy/<widget id>`, and Shopify adds `/identity`.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import rls, shopify_identity
from app.config import settings
from app.db import get_db
from app.deps import get_chat_session
from app.models import Project, SessionCustomer
from app.release import ReleasingRoute
from app.security.crypto import SecretsError, get_token_cipher
from app.sessions import ResolvedSession
from app.stores.connections import StoreConnectionError, load_admin_credentials

router = APIRouter(prefix="/api", route_class=ReleasingRoute)

REFUSED = "This request could not be verified."


class ShopperOut(BaseModel):
    customer: bool
    proof: str | None = None
    who: str | None = None


class ProofIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proof: str = Field(max_length=200)


def get_customer_fetcher():
    """Reads a customer's name and email from the store. Tests replace it."""
    return shopify_identity.fetch_details


def _on() -> None:
    if not settings.shopify_identity_enabled:
        raise HTTPException(status_code=404, detail="Not Found")


@router.get("/shopify/proxy/{widget_id}/identity", response_model=ShopperOut, response_model_exclude_none=True)
def shopify_proxy_identity(widget_id: str, request: Request, response: Response, db: Session = Depends(get_db)) -> ShopperOut:
    _on()
    response.headers["Cache-Control"] = "no-store"
    params = list(request.query_params.multi_items())
    values = dict(params)
    refused = HTTPException(status_code=403, detail=REFUSED)  # one answer for every reason
    if len(widget_id) > 64:
        raise refused
    rls.use(db, widget_id=widget_id)
    project = db.scalar(select(Project).where(Project.public_widget_id == widget_id))
    if project is None or project.status != "active":
        raise refused
    rls.use(db, project_id=project.id, widget_id=None)
    try:
        found = shopify_identity.load_secret(db, get_token_cipher(), project.id)
    except SecretsError:
        raise refused from None
    if found is None:
        raise refused
    secret, shop_domain = found
    if not (
        shopify_identity.signature_is_right(params, secret)
        and values.get("shop") == shop_domain
        and shopify_identity.is_recent(values.get("timestamp", ""))
    ):
        raise refused
    customer_id = values.get("logged_in_customer_id", "")
    if customer_id and not shopify_identity.is_customer_id(customer_id):
        raise refused
    project_id = project.id
    if shopify_identity.note_confirmed(db, project_id):
        db.commit()
    if not customer_id:
        return ShopperOut(customer=False)
    return ShopperOut(
        customer=True,
        proof=shopify_identity.make_proof(project_id, customer_id),
        who=shopify_identity.visitor_tag(project_id, customer_id),
    )


@router.post("/identity", status_code=204)
def identify(
    body: ProofIn,
    visitor: ResolvedSession = Depends(get_chat_session),
    db: Session = Depends(get_db),
    fetch_details=Depends(get_customer_fetcher),
) -> Response:
    _on()
    proved = shopify_identity.read_proof(body.proof)
    if proved is None or proved[0] != visitor.project_id:
        raise HTTPException(status_code=403, detail=REFUSED)
    customer_id = proved[1]
    rls.use(db, project_id=visitor.project_id)
    link = shopify_identity.linked_customer(db, visitor.project_id, visitor.session_id)
    if link is None:
        db.add(SessionCustomer(session_id=visitor.session_id, project_id=visitor.project_id, customer_id=customer_id))
        try:
            db.commit()
        except IntegrityError:  # another tab of the same browser linked it a moment ago
            db.rollback()
            link = shopify_identity.linked_customer(db, visitor.project_id, visitor.session_id)
            if link is None:
                raise HTTPException(status_code=409, detail="Please try again.") from None
    if link is not None:
        # One session, one person: a second customer in the same browser gets a new session (the widget does that).
        if link.customer_id != customer_id:
            raise HTTPException(status_code=409, detail="This chat belongs to another customer.")
        return Response(status_code=204)
    try:
        credentials = load_admin_credentials(db, get_token_cipher(), project_id=visitor.project_id)
    except (SecretsError, StoreConnectionError):
        credentials = None
    db.commit()  # no connection is held while the store is asked
    if credentials is None:
        return Response(status_code=204)
    name, email = fetch_details(credentials, customer_id)
    link = shopify_identity.linked_customer(db, visitor.project_id, visitor.session_id)
    if link is not None and (name or email):
        link.name, link.email = name, email
        db.commit()
    return Response(status_code=204)
