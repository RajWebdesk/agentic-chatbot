"""The shopper's own cart on a Shopify storefront (the "browser cart"; docs/BROWSER_CART_DESIGN.md).

The chat widget runs on the store's website, so it alone can read and change the cart the shopper sees (Shopify's `/cart.js`,
`/cart/add.js`, `/cart/change.js` with the visitor's own cookie). The widget sends a snapshot with each message; the cart tools
answer from it and queue operations that the widget then carries out.

Everything that comes from the browser is untrusted: strict shapes, no extra fields, small limits. A snapshot can only describe
the visitor's own cart. The operations are built by the backend from validated tool arguments, never from the AI's free text.
"""

import re
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.validators import reject_nul

MAX_LINES = 50
MAX_OPS_PER_REPLY = 10

_Text = Annotated[str, StringConstraints(strip_whitespace=True), AfterValidator(reject_nul)]
_VARIANT_NUMBER = re.compile(r"(\d{1,20})$")


class BrowserCartLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: Annotated[_Text, Field(min_length=1, max_length=200)]  # Shopify's line key; used only to change or remove this line
    variant_id: Annotated[str, Field(pattern=r"^\d{1,20}$")]
    product_title: Annotated[_Text, Field(max_length=200)]
    variant_title: Annotated[_Text, Field(max_length=200)] = ""
    quantity: int = Field(ge=1, le=10_000)
    unit_price_minor: int = Field(ge=0, le=10**10)


class BrowserCart(BaseModel):
    """What `/cart.js` showed just before the message was sent."""

    model_config = ConfigDict(extra="forbid")

    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    lines: Annotated[list[BrowserCartLine], Field(max_length=MAX_LINES)] = []

    @model_validator(mode="after")
    def _keys_are_unique(self) -> "BrowserCart":
        keys = [line.key for line in self.lines]
        if len(set(keys)) != len(keys):
            raise ValueError("cart line keys must be unique")
        return self


class CartOp(BaseModel):
    """One operation the widget must run on the shopper's cart. `add` names a variant; `change` names a cart line by its key
    (quantity 0 removes the line)."""

    op: Literal["add", "change"]
    variant_id: int | None = None
    key: str | None = None
    quantity: int = Field(ge=0, le=20)


def numeric_variant_id(variant_id: str) -> int | None:
    """'gid://shopify/ProductVariant/123' or '123' -> 123. None for anything else (the AI must copy ids, never invent them)."""
    match = _VARIANT_NUMBER.search(variant_id.strip())
    if match is None:
        return None
    if "/" in variant_id and "ProductVariant" not in variant_id:
        return None
    return int(match.group(1))
