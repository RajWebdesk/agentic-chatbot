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


# --- outputs ---


class ErrorCode(StrEnum):
    INVALID_ARGUMENTS = "invalid_arguments"  # the AI sent bad or missing arguments
    NOT_FOUND = "not_found"  # no such product (or nothing matched)
    NOT_ALLOWED = "not_allowed"  # this project may not use this tool
    STORE_NOT_CONNECTED = "store_not_connected"
    UNSUPPORTED = "unsupported"  # this store platform cannot do that (retrying will not help)
    UNAVAILABLE = "unavailable"  # the store or search is down or failed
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
