"""Phase 3, Step A: tool argument and result shapes."""

import json

import pytest
from pydantic import ValidationError

from app.tools.schemas import (
    CheckInventoryArgs,
    ErrorCode,
    GetProductDetailsArgs,
    SearchKnowledgeArgs,
    SearchProductsArgs,
    ToolResult,
)

ALL_ARGS = [SearchProductsArgs, GetProductDetailsArgs, CheckInventoryArgs, SearchKnowledgeArgs]


# --- arguments ---


def test_search_products_defaults():
    args = SearchProductsArgs()
    assert args.query is None and args.limit == 5 and args.in_stock_only is False


def test_search_products_accepts_a_typical_request():
    args = SearchProductsArgs(query="  black shoes ", max_price=2000, in_stock_only=True, limit=3)
    assert args.query == "black shoes"  # trimmed
    assert args.max_price == 2000


@pytest.mark.parametrize(
    "bad",
    [
        {"limit": 0},
        {"limit": 11},
        {"min_price": -1},
        {"max_price": 10_000_001},
        {"min_price": 500, "max_price": 100},
        {"query": "x" * 101},
        {"category": "x" * 51},
        {"query": "bad\u0000text"},
        {"max_price": "cheap"},
    ],
)
def test_search_products_rejects_bad_arguments(bad):
    with pytest.raises(ValidationError):
        SearchProductsArgs(**bad)


@pytest.mark.parametrize("args_class", ALL_ARGS)
def test_the_ai_can_never_supply_a_project(args_class):
    """No tool has a project field, and unknown fields are refused outright."""
    assert "project_id" not in args_class.model_json_schema().get("properties", {})
    required = {"product_id": "P1001", "question": "returns?"}
    valid = {k: v for k, v in required.items() if k in args_class.model_fields}
    with pytest.raises(ValidationError):
        args_class(**valid, project_id="00000000-0000-0000-0000-000000000002")


@pytest.mark.parametrize("args_class", [GetProductDetailsArgs, CheckInventoryArgs])
@pytest.mark.parametrize(
    "bad_id",
    ["", "has space", "quote'; DROP TABLE x;--", "a" * 65, "../../etc", "<script>", "id\u0000"],
)
def test_product_id_must_look_like_an_id(args_class, bad_id):
    with pytest.raises(ValidationError):
        args_class(product_id=bad_id)


@pytest.mark.parametrize("good_id", ["P1001", "gid://shopify/Product/8123456789", "abc-123_x.y"])
def test_real_looking_product_ids_are_accepted(good_id):
    assert GetProductDetailsArgs(product_id=good_id).product_id == good_id


def test_product_id_is_required():
    with pytest.raises(ValidationError):
        GetProductDetailsArgs()


def test_check_inventory_options_are_optional_and_trimmed():
    args = CheckInventoryArgs(product_id="P1006", size=" M ", color="Blue")
    assert (args.size, args.color) == ("M", "Blue")
    assert CheckInventoryArgs(product_id="P1006").size is None


@pytest.mark.parametrize("bad", ["", "   ", "q" * 301, "bad\u0000"])
def test_knowledge_question_limits(bad):
    with pytest.raises(ValidationError):
        SearchKnowledgeArgs(question=bad)


@pytest.mark.parametrize("args_class", ALL_ARGS)
def test_every_argument_has_a_description_for_the_ai(args_class):
    schema = args_class.model_json_schema()
    missing = [name for name, prop in schema["properties"].items() if "description" not in prop]
    assert missing == []


# --- results ---


def test_success_result_carries_data_only():
    result = ToolResult.success({"products": []})
    assert result.ok and result.data == {"products": []} and result.error is None


def test_failure_result_carries_a_coded_error_only():
    result = ToolResult.failure(ErrorCode.NOT_FOUND, "No such product.")
    assert not result.ok and result.data is None
    assert result.error.code == ErrorCode.NOT_FOUND


@pytest.mark.parametrize(
    "bad",
    [
        {"ok": True},
        {"ok": False},
        {"ok": True, "data": {}, "error": {"code": "internal", "message": "x"}},
        {"ok": False, "data": {}, "error": {"code": "internal", "message": "x"}},
    ],
)
def test_a_result_cannot_be_both_or_neither(bad):
    with pytest.raises(ValidationError):
        ToolResult(**bad)


def test_error_codes_are_stable_strings():
    assert {c.value for c in ErrorCode} == {
        "invalid_arguments",
        "not_found",
        "not_allowed",
        "store_not_connected",
        "unsupported",  # added by plan task 4.12: the store platform cannot do what was asked
        "unavailable",
        "refused",  # Phase 9: the store would not make a cart change
        "rate_limited",  # Phase 9: too many order-lookup guesses
        "timeout",
        "internal",
    }


def test_results_convert_to_plain_json():
    result = ToolResult.failure(ErrorCode.TIMEOUT, "Took too long.")
    text = json.dumps(result.model_dump(mode="json"))
    assert json.loads(text)["error"]["code"] == "timeout"


def test_sort_accepts_only_the_three_known_orders():
    assert SearchProductsArgs().sort == "relevance"
    assert SearchProductsArgs(sort="price_asc").sort == "price_asc"
    assert SearchProductsArgs(sort="price_desc").sort == "price_desc"
    for bad in ("cheapest", "PRICE_ASC", "", "price", "random()"):
        with pytest.raises(ValidationError):
            SearchProductsArgs(sort=bad)
