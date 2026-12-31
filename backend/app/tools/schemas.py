"""Input and output shapes for the agent's tools.

INPUT models describe what the AI may send. Their field descriptions are shown to the AI,
so they are written as instructions. Rules that never change:

  * No input model has a project or store field. The backend adds the project itself;
    the AI cannot choose, or even mention, a project.
  * Unknown fields are rejected (extra="forbid"), so a made-up `project_id` is an error.
  * Every text field has a length limit, and no text may contain the NUL character.

OUTPUT is always a `ToolResult`: either `data` or a safe `error`.
"""

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.pictures.colours import COLOURS
from app.validators import reject_nul

SafeText = Annotated[str, StringConstraints(strip_whitespace=True), AfterValidator(reject_nul)]

# Store product ids look like "P1001" or "gid://shopify/Product/123": letters, digits and
# a few separators only. This also keeps odd characters out of logs and stored records.
def _no_parent_path(value: str) -> str:
    # "../" would let an id climb out of a URL path if a later adapter ever builds one.
    if ".." in value:
        raise ValueError("Product id contains '..'")
    return value


ProductId = Annotated[
    str,
    StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9_\-:/.]{1,64}$"),
    AfterValidator(_no_parent_path),
]


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchProductsArgs(ToolArgs):
    query: Annotated[SafeText, Field(max_length=100)] | None = Field(
        default=None,
        description=(
            "A few plain keywords describing what the customer wants, such as 'black shoes' "
            "or 'cotton shirt'. Leave empty to browse using only the filters."
        ),
    )
    category: Annotated[SafeText, Field(max_length=50)] | None = Field(
        default=None,
        description="Optional product category or type, such as 'shoes' or 'shirts' (use the words the customer used).",
    )
    min_price: float | None = Field(
        default=None, ge=0, le=10_000_000,
        description="Optional lowest price, in the store's main currency unit (rupees).",
    )
    max_price: float | None = Field(
        default=None, ge=0, le=10_000_000,
        description="Optional highest price, in the store's main currency unit (rupees). "
        "For 'under 2000 rupees' use 2000.",
    )
    in_stock_only: bool = Field(
        default=False, description="True to hide products that are completely sold out."
    )
    limit: int = Field(default=5, ge=1, le=10, description="How many products to return (1 to 10).")
    sort: Literal["relevance", "price_asc", "price_desc"] = Field(
        default="relevance",
        description=(
            "Order of the results. Use 'price_asc' for 'cheapest' or 'lowest price', 'price_desc' for "
            "'most expensive', and 'relevance' (the default) otherwise."
        ),
    )

    @model_validator(mode="after")
    def _price_range_makes_sense(self) -> "SearchProductsArgs":
        if self.min_price is not None and self.max_price is not None and self.min_price > self.max_price:
            raise ValueError("min_price cannot be higher than max_price")
        return self


class SearchByPictureArgs(ToolArgs):
    looks: Annotated[SafeText, Field(max_length=200)] | None = Field(
        default=None,
        description=(
            "What the product should look like, in plain English: its pattern, style or what is drawn on it, such as "
            "'mountains and trees' or 'cartoon characters'. Translate if the customer used another language. Leave empty when "
            "only a colour is asked for."
        ),
    )
    colour: Literal[COLOURS] | None = Field(
        default=None, description="The colour the customer asks for, as the nearest of these (navy is blue, maroon is red)."
    )
    use_customer_photo: bool = Field(
        default=False, description="True when the customer sent a photo with this message and wants that product or one like it."
    )
    min_price: float | None = Field(default=None, ge=0, le=10_000_000, description="Optional lowest price (main currency unit).")
    max_price: float | None = Field(default=None, ge=0, le=10_000_000, description="Optional highest price (main currency unit).")
    in_stock_only: bool = Field(default=False, description="True to hide products that are completely sold out.")
    limit: int = Field(default=5, ge=1, le=8, description="How many products to return (1 to 8).")

    @model_validator(mode="after")
    def _something_to_look_for(self) -> "SearchByPictureArgs":
        if not (self.looks or self.colour or self.use_customer_photo):
            raise ValueError("Give looks, colour or use_customer_photo")
        return self


class GetProductDetailsArgs(ToolArgs):
    product_id: ProductId = Field(
        description="The product id exactly as returned by search_products (copy it unchanged)."
    )


class CompareProductsArgs(ToolArgs):
    product_ids: list[ProductId] = Field(
        min_length=2,
        max_length=4,
        description=(
            "Two to four different product ids exactly as returned by search_products (copy them unchanged), "
            "for the products the customer wants compared."
        ),
    )

    @model_validator(mode="after")
    def _ids_must_differ(self) -> "CompareProductsArgs":
        if len(set(self.product_ids)) != len(self.product_ids):
            raise ValueError("Compare different products: the same id was given twice.")
        return self


class CheckInventoryArgs(ToolArgs):
    product_id: ProductId = Field(
        description="The product id exactly as returned by search_products (copy it unchanged)."
    )
    size: Annotated[SafeText, Field(max_length=30)] | None = Field(
        default=None, description="Optional size to check, written as the product lists it (e.g. 'M' or '9')."
    )
    color: Annotated[SafeText, Field(max_length=30)] | None = Field(
        default=None, description="Optional colour to check, written as the product lists it (e.g. 'Black')."
    )


class SearchKnowledgeArgs(ToolArgs):
    question: Annotated[SafeText, Field(min_length=1, max_length=300)] = Field(
        description=(
            "The customer's question about store policies or information, such as returns, "
            "shipping or warranty, rewritten as a short self-contained question."
        )
    )


class LookupOrderArgs(ToolArgs):
    order_number: Annotated[SafeText, Field(min_length=1, max_length=20)] = Field(
        description="The order number the customer gives, such as 1001 or #1001. Ask the customer for it; never guess it."
    )
    contact: Annotated[SafeText, Field(min_length=3, max_length=120)] = Field(
        description=(
            "The email address OR the phone number the customer used when ordering, exactly as the customer typed it. "
            "Ask the customer for it; never guess it and never reuse one from a different order."
        )
    )


class RequestHumanHelpArgs(ToolArgs):
    reason: Annotated[SafeText, Field(min_length=3, max_length=500)] = Field(
        description=(
            "Why the customer needs a person, in a sentence or two, as the customer put it. Do not include passwords, card "
            "numbers or other secrets."
        )
    )


class CheckReturnEligibilityArgs(ToolArgs):
    order_number: Annotated[SafeText, Field(min_length=1, max_length=20)] = Field(
        description="The number of an order the customer has ALREADY proved is theirs with lookup_order in this chat."
    )


class RequestReturnArgs(ToolArgs):
    order_number: Annotated[SafeText, Field(min_length=1, max_length=20)] = Field(
        description="The number of an order the customer has ALREADY proved is theirs with lookup_order in this chat."
    )
    reason: Annotated[SafeText, Field(min_length=3, max_length=300)] = Field(
        description="Why the customer wants to return it, in their own words, short. Ask the customer; never invent it."
    )


class GetCartArgs(ToolArgs):
    """No arguments: the cart is always the current visitor's own, chosen by the backend."""


class CartChangeArgs(ToolArgs):
    op: Literal["add", "set_quantity", "remove"] = Field(
        description="add: put an item in the cart. set_quantity: change how many of a cart line. remove: take a line out."
    )
    variant_id: Annotated[SafeText, Field(min_length=1, max_length=200)] | None = Field(
        default=None,
        description="For add only: the variant id of the exact size/colour, copied from a product's details. Never invented.",
    )
    line: int | None = Field(
        default=None, ge=1, le=50,
        description="For set_quantity and remove: the line NUMBER exactly as shown in the latest cart result (1 is the first line).",
    )
    quantity: int | None = Field(default=None, ge=1, le=20, description="For add and set_quantity: how many (1 to 20).")

    @model_validator(mode="after")
    def _has_what_the_operation_needs(self) -> "CartChangeArgs":
        if self.op == "add" and (not self.variant_id or self.quantity is None or self.line is not None):
            raise ValueError("add needs variant_id and quantity, and no line")
        if self.op == "set_quantity" and (self.line is None or self.quantity is None or self.variant_id):
            raise ValueError("set_quantity needs line and quantity, and no variant_id")
        if self.op == "remove" and (self.line is None or self.quantity is not None or self.variant_id):
            raise ValueError("remove needs only line")
        return self


class ChangeCartArgs(ToolArgs):
    changes: Annotated[list[CartChangeArgs], Field(min_length=1, max_length=10)] = Field(
        description="One or more changes to the customer's cart, applied together. Line numbers refer to the cart as last shown."
    )


# --- outputs ---


class ErrorCode(StrEnum):
    INVALID_ARGUMENTS = "invalid_arguments"  # the AI sent bad or missing arguments
    NOT_FOUND = "not_found"  # no such product (or nothing matched)
    NOT_ALLOWED = "not_allowed"  # this project may not use this tool
    STORE_NOT_CONNECTED = "store_not_connected"
    UNSUPPORTED = "unsupported"  # this store platform cannot do that (retrying will not help)
    UNAVAILABLE = "unavailable"  # the store or search is down or failed
    REFUSED = "refused"  # the store would not do that (out of stock, too many, no such item); the message says why
    RATE_LIMITED = "rate_limited"  # too many tries; do not retry now
    TIMEOUT = "timeout"
    INTERNAL = "internal"  # a bug on our side; details are only logged


class ToolError(BaseModel):
    code: ErrorCode
    # Safe to show the AI and the customer: no secrets, no internal details.
    message: str


class ToolResult(BaseModel):
    """What the AI receives after a tool runs: either `data`, or an `error`, never both."""

    ok: bool
    data: dict[str, Any] | None = None
    error: ToolError | None = None

    @model_validator(mode="after")
    def _exactly_one_of_data_or_error(self) -> "ToolResult":
        if self.ok and (self.data is None or self.error is not None):
            raise ValueError("a successful result needs data and no error")
        if not self.ok and (self.error is None or self.data is not None):
            raise ValueError("a failed result needs an error and no data")
        return self

    @classmethod
    def success(cls, data: dict[str, Any]) -> "ToolResult":
        return cls(ok=True, data=data)

    @classmethod
    def failure(cls, code: ErrorCode, message: str) -> "ToolResult":
        return cls(ok=False, error=ToolError(code=code, message=message))


class KnowledgeSnippet(BaseModel):
    source_title: str  # which document it came from, so the answer can cite it
    text: str


class KnowledgeSearchData(BaseModel):
    found: bool
    snippets: list[KnowledgeSnippet]
