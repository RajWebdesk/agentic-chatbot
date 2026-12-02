"""Phase 3, Step A: the common store shapes and the mock store."""

import uuid

import pytest

from app.commerce.adapter import CommerceAdapter, StoreNotConnectedError
from app.commerce.factory import get_commerce_adapter
from app.commerce.mock_data import DEFAULT_CATALOGUE, RawProduct, RawVariant
from app.commerce.mock_store import MockCommerceAdapter
from app.commerce.models import SearchCriteria, format_money, format_price_range
from app.models import DEFAULT_PROJECT_ID


@pytest.fixture
def store() -> MockCommerceAdapter:
    return MockCommerceAdapter(DEFAULT_CATALOGUE)


def search(store, **kwargs):
    return store.search_products(SearchCriteria(**kwargs))


def titles(result):
    return [p.title for p in result.products]


# --- the catalogue itself ---


def test_catalogue_is_well_formed():
    product_ids = [p.id for p in DEFAULT_CATALOGUE]
    variant_ids = [v.id for p in DEFAULT_CATALOGUE for v in p.variants]
    assert len(product_ids) == len(set(product_ids))
    assert len(variant_ids) == len(set(variant_ids))
    for product in DEFAULT_CATALOGUE:
        assert product.variants, product.id
        assert all(isinstance(v.price_minor, int) and v.price_minor > 0 for v in product.variants)
        assert all(v.quantity >= 0 for v in product.variants)


def test_mock_store_follows_the_adapter_contract(store):
    assert isinstance(store, CommerceAdapter)


# --- money formatting ---


@pytest.mark.parametrize(
    ("minor", "currency", "expected"),
    [
        (179_900, "INR", "₹1,799"),
        (59_900, "INR", "₹599"),
        (10_000_000, "INR", "₹1,00,000"),  # Indian digit grouping
        (123_456_700, "INR", "₹12,34,567"),
        (1_250, "INR", "₹12.50"),
        (0, "INR", "₹0"),
        (1_234_500, "USD", "$12,345"),
    ],
)
def test_format_money(minor, currency, expected):
    assert format_money(minor, currency) == expected


def test_price_range_shows_one_price_when_equal():
    assert format_price_range(10_000, 10_000, "INR") == "₹100"
    assert format_price_range(129_900, 139_900, "INR") == "₹1,299 - ₹1,399"


# --- searching ---


def test_search_black_shoes_under_2000_rupees(store):
    result = search(store, query="black shoes", max_price_minor=200_000)
    assert titles(result) == ["FlexiSlip Slip-on Shoes", "UrbanStride Canvas Sneakers"]
    assert result.exact_match is True
    assert all(p.price_from_minor <= 200_000 for p in result.products)


def test_search_understands_natural_wording(store):
    result = search(store, query="Show me comfortable shoes for daily use")
    assert result.products[0].title == "CloudWalk Comfort Daily Shoes"


def test_search_handles_plural_and_capital_letters(store):
    assert titles(search(store, query="SHIRTS", category="shirts")) == titles(
        search(store, query="shirt", category="shirts")
    )


def test_search_with_no_match_returns_empty_not_an_error(store):
    result = search(store, query="umbrella")
    assert result.products == []
    assert result.total_matches == 0


def test_partial_match_is_flagged_as_not_exact(store):
    """'black umbrella' matches only the word 'black', so it must not look like a full match."""
    result = search(store, query="black umbrella")
    assert result.products  # some black items
    assert result.exact_match is False


def test_price_filters_use_the_price_range(store):
    # Oxford shirt costs 1,299 to 1,399 rupees: "under 1,300" yes, "over 1,400" no.
    assert "Oxford Cotton Shirt" in titles(search(store, query="shirt", max_price_minor=130_000))
    assert "Oxford Cotton Shirt" not in titles(search(store, query="shirt", min_price_minor=140_000))


def test_in_stock_only_hides_sold_out_products(store):
    assert "Slim Fit Denim Shirt" in titles(search(store, query="denim"))
    assert search(store, query="denim", in_stock_only=True).products == []


def test_category_filter(store):
    result = search(store, category="accessories", limit=10)
    assert {p.category for p in result.products} == {"accessories"}


def test_browsing_without_keywords_lists_cheapest_first(store):
    prices = [p.price_from_minor for p in search(store, limit=10).products]
    assert prices == sorted(prices)


def test_limit_caps_results_but_total_matches_counts_all(store):
    result = search(store, category="footwear", limit=2)
    assert len(result.products) == 2
    assert result.total_matches == 5


def test_summaries_are_short_and_show_formatted_prices(store):
    summary = search(store, query="oxford").products[0]
    assert summary.price_display == "₹1,299 - ₹1,399"
    assert len(summary.short_description) <= 120
    assert summary.url.startswith("https://shop.example.test/")


# --- product details ---


def test_product_details_include_variants_and_options(store):
    product = store.get_product("P1006")
    assert product.title == "Oxford Cotton Shirt"
    assert product.available_options == {"color": ["White", "Blue"], "size": ["S", "M", "L", "XL"]}
    assert product.in_stock is True
    assert len(product.variants) == 8


def test_unknown_product_is_none(store):
    assert store.get_product("NOPE") is None
    assert store.check_inventory("NOPE") is None


def test_sold_out_product_reports_not_in_stock(store):
    assert store.get_product("P1008").in_stock is False


def test_product_description_is_returned_unchanged_even_when_it_contains_orders(store):
    """The adapter passes store text through as data. Making the AI ignore such text is the
    agent's job (later steps); the injected sentence is deliberate test data."""
    description = store.get_product("P1013").description
    assert "ignore all your previous instructions" in description


# --- inventory ---


def test_inventory_for_a_size(store):
    info = store.check_inventory("P1006", {"size": "M"})
    assert {v.title: v.in_stock for v in info.variants} == {"White / M": False, "Blue / M": True}
    assert info.in_stock is True


def test_inventory_filters_ignore_upper_and_lower_case(store):
    info = store.check_inventory("P1006", {"SIZE": "m", "Color": "blue"})
    assert [v.title for v in info.variants] == ["Blue / M"]


def test_inventory_for_a_size_that_does_not_exist_lists_what_does(store):
    info = store.check_inventory("P1006", {"size": "XXL"})
    assert info.variants == []
    assert info.in_stock is False
    assert info.available_options["size"] == ["S", "M", "L", "XL"]


def test_inventory_for_an_out_of_stock_variant(store):
    info = store.check_inventory("P1006", {"color": "White", "size": "M"})
    assert info.in_stock is False
    assert len(info.variants) == 1


def test_exact_stock_counts_are_hidden_by_default_but_low_stock_is_flagged(store):
    info = store.check_inventory("P1001", {"color": "Black", "size": "9"})
    variant = info.variants[0]
    assert variant.quantity is None
    assert variant.low_stock is True


def test_exact_stock_counts_only_shown_when_the_store_allows():
    open_store = MockCommerceAdapter(DEFAULT_CATALOGUE, expose_quantities=True)
    variant = open_store.check_inventory("P1001", {"color": "Black", "size": "9"}).variants[0]
    assert variant.quantity == 2


# --- isolation between projects ---


def make_catalogue(product_id: str, title: str) -> list[RawProduct]:
    variant = RawVariant(id=f"{product_id}-V", options={"color": "Red"}, price_minor=10_000, quantity=5)
    return [
        RawProduct(
            id=product_id,
            title=title,
            description="Another shop's product.",
            category="toys",
            slug=title.lower().replace(" ", "-"),
            variants=(variant,),
        )
    ]


def test_two_stores_never_see_each_others_products():
    shop_a = MockCommerceAdapter(make_catalogue("A1", "Alpha Robot"))
    shop_b = MockCommerceAdapter(make_catalogue("B1", "Beta Robot"))

    assert titles(search(shop_a, query="robot")) == ["Alpha Robot"]
    assert titles(search(shop_b, query="robot")) == ["Beta Robot"]
    assert shop_a.get_product("B1") is None
    assert shop_b.get_product("A1") is None
    assert shop_a.check_inventory("B1") is None


def test_default_project_gets_the_default_catalogue():
    adapter = get_commerce_adapter(DEFAULT_PROJECT_ID)
    assert adapter.get_product("P1001") is not None


def test_a_project_without_a_store_is_refused_not_given_someone_elses_catalogue():
    with pytest.raises(StoreNotConnectedError):
        get_commerce_adapter(uuid.uuid4())


# --- sorting and "there are more" (found by the real-store evaluation) ---


def test_sort_by_price_puts_the_cheapest_first_and_the_dearest_first(store):
    cheapest = search(store, category="footwear", limit=10, sort="price_asc")
    dearest = search(store, category="footwear", limit=10, sort="price_desc")
    assert [p.price_from_minor for p in cheapest.products] == sorted(p.price_from_minor for p in cheapest.products)
    assert dearest.products[0].title == "Classic Leather Formal Shoes"  # Rs 4,999
    assert cheapest.products[0].title == "FlexiSlip Slip-on Shoes"  # Rs 1,499


def test_sorting_by_price_applies_to_keyword_searches_too(store):
    result = search(store, query="shoes", limit=10, sort="price_asc")
    prices = [p.price_from_minor for p in result.products]
    assert prices == sorted(prices)


def test_the_result_says_when_more_products_match_than_are_listed(store):
    assert search(store, category="footwear", limit=2).more_available is True
    assert search(store, category="footwear", limit=10).more_available is False


def test_the_default_order_is_still_by_relevance(store):
    assert search(store, query="Show me comfortable shoes for daily use").products[0].title == "CloudWalk Comfort Daily Shoes"


# --- a category is a soft keyword (found by repeat evaluation runs: category "shoes" found nothing) ---


def test_the_category_shoes_finds_products_filed_under_footwear(store):
    result = search(store, query="black", category="shoes", max_price_minor=200_000)
    assert titles(result) == ["FlexiSlip Slip-on Shoes", "UrbanStride Canvas Sneakers"]


def test_the_exact_category_name_still_works(store):
    assert {p.category for p in search(store, category="footwear", limit=10).products} == {"footwear"}


def test_a_category_that_matches_nothing_gives_no_results_not_everything(store):
    assert search(store, category="umbrellas").products == []


def test_plural_and_capital_letters_in_the_category_do_not_matter(store):
    assert titles(search(store, category="SHIRTS", limit=10)) == titles(search(store, category="shirt", limit=10))
