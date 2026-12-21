"""Product details give every variant's price as text (so the response check accepts it) and say when to ask which variant."""

from app.commerce.mock_data import DEFAULT_CATALOGUE
from app.commerce.mock_store import MockCommerceAdapter
from app.commerce.models import format_money
from app.agent.grounding import check_grounding
from app.tools import commerce_tools
from app.tools.schemas import GetProductDetailsArgs


class _Context:
    def commerce(self):
        return MockCommerceAdapter(DEFAULT_CATALOGUE)


def _product_with_variants():
    for product in DEFAULT_CATALOGUE:
        if len(product.variants) > 1:
            return product
    raise AssertionError("the mock catalogue has no product with several variants")


def test_every_variant_has_a_readable_price():
    product = _product_with_variants()
    data = commerce_tools.get_product_details(GetProductDetailsArgs(product_id=product.id), _Context())
    for shown, variant in zip(data["variants"], product.variants):
        assert shown["price_display"] == format_money(variant.price_minor, product.currency)


def test_a_multi_variant_product_tells_the_assistant_to_ask_which_one():
    product = _product_with_variants()
    data = commerce_tools.get_product_details(GetProductDetailsArgs(product_id=product.id), _Context())
    assert "ask which one" in data["note"]


def test_the_response_check_accepts_a_variant_price_quoted_from_the_details():
    product = _product_with_variants()
    data = commerce_tools.get_product_details(GetProductDetailsArgs(product_id=product.id), _Context())
    variant = data["variants"][-1]
    answer = f"The {variant['title']} costs {variant['price_display']}."
    assert check_grounding(answer, tool_results=str(data)) == []
