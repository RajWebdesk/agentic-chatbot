"""The Shopify adapter on a fake Shopify, including the real agent tools running on top of it."""

import json

import httpx2
import pytest

from app.commerce.adapter import CommerceAdapter, StoreAuthenticationError, StoreUnavailableError
from app.commerce.models import SearchCriteria
from app.commerce.shopify.adapter import ShopifyCommerceAdapter
from app.tools.context import ToolContext
from app.tools.default_registry import default_registry
from app.tools.executor import execute_tool
from app.tools.permissions import ALL_TOOL_NAMES
from shopify_helpers import (
    PROJECT, RUNNING, SLIPONS, SNEAKERS, FakeShopify, graphql, make_client, product_node, variant_node,
)


@pytest.fixture
def fake() -> FakeShopify:
    shop = FakeShopify()
    shop.products = {p["id"]: p for p in (SNEAKERS, SLIPONS, RUNNING)}
    shop.search_results = lambda text: [SLIPONS, SNEAKERS] if "black" in text else []
    return shop


@pytest.fixture
def adapter(fake) -> ShopifyCommerceAdapter:
    return ShopifyCommerceAdapter(make_client(fake))


def search(adapter, **kwargs):
    return adapter.search_products(SearchCriteria(**kwargs))


def test_it_follows_the_adapter_contract(adapter):
    assert isinstance(adapter, CommerceAdapter)


# --- searching ---


def test_search_returns_summaries(adapter):
    result = search(adapter, query="black shoes")
    assert [p.title for p in result.products] == ["FlexiSlip Slip-on Shoes", "UrbanStride Canvas Sneakers"]
    assert [p.price_display for p in result.products] == ["₹1,499", "₹1,799"]
    assert result.exact_match is True and result.total_matches == 2


def test_the_search_text_sent_to_shopify_is_clean_and_filtered(adapter, fake):
    search(adapter, query="Do you have black shoes under 2000 rupees?", max_price_minor=200000, in_stock_only=True)
    variables = fake.requests[0]["variables"]
    assert variables["query"] == "black shoes available_for_sale:true variants.price:<=2000"
    assert variables["sortKey"] == "RELEVANCE" and variables["first"] == 10


def test_a_search_with_no_words_browses_cheapest_first(adapter, fake):
    search(adapter, max_price_minor=200000)
    assert fake.requests[0]["variables"]["sortKey"] == "PRICE"


def test_search_operators_cannot_reach_shopify(adapter, fake):
    search(adapter, query='black" OR vendor:Evil title:*')
    sent = fake.requests[0]["variables"]["query"]
    assert ":" not in sent and '"' not in sent and "*" not in sent and "OR" not in sent.split()


def test_when_nothing_matches_every_word_it_tries_any_word_and_says_so(fake):
    fake.search_results = lambda text: [SLIPONS] if text.startswith("(") else []
    result = search(ShopifyCommerceAdapter(make_client(fake)), query="black umbrella")
    assert [r["variables"]["query"] for r in fake.requests] == ["black umbrella", "(black OR umbrella)"]
    assert [p.title for p in result.products] == ["FlexiSlip Slip-on Shoes"]
    assert result.exact_match is False


def test_no_results_at_all_is_an_empty_exact_result(fake):
    result = search(ShopifyCommerceAdapter(make_client(fake)), query="umbrella")
    assert result.products == [] and result.total_matches == 0 and result.exact_match is True


def test_results_are_filtered_again_on_our_side(fake):
    fake.search_results = lambda text: [RUNNING, SLIPONS]  # Shopify ignored the price filter
    result = search(ShopifyCommerceAdapter(make_client(fake)), query="shoes", max_price_minor=200000)
    assert [p.title for p in result.products] == ["FlexiSlip Slip-on Shoes"]


def test_the_limit_caps_results_but_the_total_counts_all(fake):
    fake.search_results = lambda text: [SLIPONS, SNEAKERS, RUNNING]
    result = search(ShopifyCommerceAdapter(make_client(fake)), query="shoes", limit=2)
    assert len(result.products) == 2 and result.total_matches == 3


def test_unusable_products_in_the_results_are_skipped(fake):
    fake.search_results = lambda text: [{"id": "gid://shopify/Product/9"}, SLIPONS, None, "junk"]
    result = search(ShopifyCommerceAdapter(make_client(fake)), query="shoes")
    assert [p.title for p in result.products] == ["FlexiSlip Slip-on Shoes"]


# --- product details ---


def test_product_details(adapter):
    product = adapter.get_product("gid://shopify/Product/101")
    assert product.title == "UrbanStride Canvas Sneakers"
    assert product.available_options == {"color": ["Black", "White"], "size": ["8", "9"]}


@pytest.mark.parametrize("not_shopify", ["P1006", "", "gid://shopify/Order/1", "gid://shopify/Product/abc", "../../etc", "gid://shopify/Product/1; DROP"])
def test_an_id_that_is_not_a_shopify_product_id_never_reaches_the_store(adapter, fake, not_shopify):
    assert adapter.get_product(not_shopify) is None
    assert adapter.check_inventory(not_shopify) is None
    assert fake.requests == []


def test_an_unknown_or_unpublished_product_is_simply_not_found(adapter, fake):
    assert adapter.get_product("gid://shopify/Product/999999") is None  # the store answers node: null


# --- inventory ---


def test_inventory_for_a_size_and_colour(adapter):
    info = adapter.check_inventory("gid://shopify/Product/101", {"size": "8", "color": "white"})
    assert [(v.title, v.in_stock) for v in info.variants] == [("White / 8", False)]
    assert info.in_stock is False


def test_low_stock_is_flagged_but_the_count_is_hidden(adapter):
    info = adapter.check_inventory("gid://shopify/Product/101", {"color": "Black", "size": "9"})
    assert info.variants[0].low_stock is True and info.variants[0].quantity is None


def test_a_size_that_does_not_exist_lists_what_does(adapter):
    info = adapter.check_inventory("gid://shopify/Product/101", {"size": "13"})
    assert info.variants == [] and info.in_stock is False
    assert info.available_options["size"] == ["8", "9"]


def test_exact_counts_are_shown_only_when_the_store_allows(fake):
    open_adapter = ShopifyCommerceAdapter(make_client(fake), expose_quantities=True)
    info = open_adapter.check_inventory("gid://shopify/Product/101", {"color": "Black", "size": "9"})
    assert info.variants[0].quantity == 2


def test_if_the_token_may_not_read_stock_levels_it_asks_again_without_them(fake):
    denied = graphql(None, errors=[{"message": "denied", "extensions": {"code": "ACCESS_DENIED"}}])
    fake.script = [denied, graphql({"node": SNEAKERS})]
    adapter = ShopifyCommerceAdapter(make_client(fake))

    product = adapter.get_product("gid://shopify/Product/101")
    assert product is not None
    assert "quantityAvailable" in fake.requests[0]["query"]
    assert "quantityAvailable" not in fake.requests[1]["query"]

    fake.requests.clear()  # it remembers: later calls do not ask for stock levels again
    adapter.get_product("gid://shopify/Product/101")
    assert "quantityAvailable" not in fake.requests[0]["query"]


def test_a_rejected_connection_is_not_hidden_by_that_fallback(fake):
    denied = graphql(None, errors=[{"message": "denied", "extensions": {"code": "ACCESS_DENIED"}}])
    fake.script = [denied, denied]
    with pytest.raises(StoreAuthenticationError):
        ShopifyCommerceAdapter(make_client(fake)).get_product("gid://shopify/Product/101")


def test_store_failures_reach_the_caller_as_store_errors(fake):
    fake.script = [httpx2.Response(500, text="boom"), httpx2.Response(500, text="boom")]
    with pytest.raises(StoreUnavailableError):
        ShopifyCommerceAdapter(make_client(fake)).get_product("gid://shopify/Product/101")


# --- the real agent tools on top of the Shopify adapter ---


def tool_context(adapter) -> ToolContext:
    return ToolContext(project_id=PROJECT, allowed_tools=ALL_TOOL_NAMES, commerce_resolver=lambda pid: adapter)


def run(adapter, name, arguments):
    return execute_tool(default_registry, name, arguments, tool_context(adapter))


def test_the_search_tool_works_on_shopify_data(adapter):
    result = run(adapter, "search_products", {"query": "black shoes", "max_price": 2000}).result
    assert result.ok
    assert [p["price_display"] for p in result.data["products"]] == ["₹1,499", "₹1,799"]
    assert result.data["products"][0]["url"].startswith("https://agentic-chatbot-dev.myshopify.com/products/")


def test_the_details_tool_works_on_shopify_data(adapter):
    result = run(adapter, "get_product_details", {"product_id": "gid://shopify/Product/101"}).result
    assert result.ok and result.data["title"] == "UrbanStride Canvas Sneakers"
    assert len(result.data["variants"]) == 3


def test_the_inventory_tool_understands_size_words_on_shopify_data(fake):
    fake.products["gid://shopify/Product/201"] = product_node(
        201, "Oxford Shirt", variants=[variant_node(11, {"Size": "M", "Color": "Blue"}), variant_node(12, {"Size": "L", "Color": "Blue"})]
    )
    result = run(ShopifyCommerceAdapter(make_client(fake)), "check_inventory",
                 {"product_id": "gid://shopify/Product/201", "size": "medium"}).result
    assert [v["title"] for v in result.data["variants"]] == ["M / Blue"]


def test_an_old_mock_style_id_gets_a_clear_not_found(adapter):
    execution = run(adapter, "get_product_details", {"product_id": "P1006"})
    assert execution.result.error.code.value == "not_found"


def test_a_store_outage_gives_the_ai_a_safe_error(fake):
    fake.script = [httpx2.ConnectError("down")]
    execution = run(ShopifyCommerceAdapter(make_client(fake)), "search_products", {"query": "shoes"})
    assert execution.result.error.code.value == "unavailable"
    assert "agentic-chatbot-dev" not in execution.result.error.message


def test_a_rejected_connection_gives_the_ai_a_safe_error(fake):
    fake.script = [httpx2.Response(401, json={})]
    execution = run(ShopifyCommerceAdapter(make_client(fake)), "search_products", {"query": "shoes"})
    assert execution.result.error.code.value == "unavailable"


def test_a_large_product_still_fits_in_a_tool_result(fake):
    variants = [variant_node(1000 + i, {"Color": "Black", "Size": str(i)}) for i in range(100)]
    fake.products["gid://shopify/Product/300"] = product_node(300, "Huge", variants=variants)
    execution = run(ShopifyCommerceAdapter(make_client(fake)), "get_product_details", {"product_id": "gid://shopify/Product/300"})
    assert execution.result.ok, execution.result.error
    data = execution.result.data
    assert len(json.dumps(data)) < 16000
    assert len(data["variants"]) == 40 and data["variants_total"] == 100
    assert "check_inventory" in data["note"]
    assert len(data["available_options"]["size"]) == 100  # every size is still listed
    assert data["in_stock"] is True  # computed from all variants, not only the ones shown


def test_inventory_for_a_huge_product_without_a_filter_is_capped_too(fake):
    variants = [variant_node(1000 + i, {"Color": "Black", "Size": str(i)}) for i in range(100)]
    fake.products["gid://shopify/Product/300"] = product_node(300, "Huge", variants=variants)
    adapter = ShopifyCommerceAdapter(make_client(fake))
    unfiltered = run(adapter, "check_inventory", {"product_id": "gid://shopify/Product/300"}).result
    one_size = run(adapter, "check_inventory", {"product_id": "gid://shopify/Product/300", "size": "57"}).result
    assert len(unfiltered.data["variants"]) == 40 and "variants_total" in unfiltered.data
    assert [v["title"] for v in one_size.data["variants"]] == ["Black / 57"]  # a specific question is answered exactly
    assert "variants_total" not in one_size.data

def test_two_projects_with_different_stores_never_mix():
    shop_a, shop_b = FakeShopify(), FakeShopify()
    shop_a.search_results = lambda text: [SNEAKERS]
    shop_b.search_results = lambda text: [RUNNING]
    adapters = {"a": ShopifyCommerceAdapter(make_client(shop_a)), "b": ShopifyCommerceAdapter(make_client(shop_b))}
    assert [p.title for p in search(adapters["a"], query="shoes").products] == ["UrbanStride Canvas Sneakers"]
    assert [p.title for p in search(adapters["b"], query="shoes").products] == ["TrailMax Running Shoes"]


# --- sorting and "more results exist" ---


def test_price_sorting_is_sent_to_shopify(adapter, fake):
    search(adapter, query="snowboard", sort="price_asc")
    search(adapter, query="snowboard", sort="price_desc")
    search(adapter, query="snowboard")
    sent = [(r["variables"]["sortKey"], r["variables"]["reverse"]) for r in fake.requests]
    assert sent == [("PRICE", False), ("PRICE", True), ("RELEVANCE", False)]


def test_browsing_without_words_is_cheapest_first_by_default(adapter, fake):
    search(adapter)
    assert (fake.requests[0]["variables"]["sortKey"], fake.requests[0]["variables"]["reverse"]) == ("PRICE", False)


def test_shopify_saying_there_are_more_pages_is_passed_on(fake):
    adapter = ShopifyCommerceAdapter(make_client(fake))
    assert search(adapter, query="black shoes").more_available is False
    fake.has_next_page = True
    assert search(adapter, query="black shoes").more_available is True


def test_more_results_than_the_limit_also_counts(fake):
    fake.search_results = lambda text: [SLIPONS, SNEAKERS, RUNNING]
    assert search(ShopifyCommerceAdapter(make_client(fake)), query="shoes", limit=2).more_available is True
