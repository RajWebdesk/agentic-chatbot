"""Phase 9, step 6 (tasks 9.3 and 9.5; D-085): the BigCommerce adapter, client and connection rules, against a fake store."""

import json
import uuid
from collections.abc import Iterator

import httpx2
import pytest
from cryptography.fernet import Fernet
from sqlalchemy.orm import Session

from app.commerce.adapter import (
    CartNotFoundError,
    CartRefusedError,
    StoreAuthenticationError,
    StoreUnavailableError,
    capability_problems,
)
from app.commerce.bigcommerce import mapping
from app.commerce.bigcommerce.adapter import BigCommerceAdapter
from app.commerce.models import CartChange, SearchCriteria
from app.db import engine
from app.projects import create_project
from app.security.crypto import SecretsError, TokenCipher
from app.stores.connections import (
    StoreConnectionError,
    load_store_credentials,
    normalise_shop_domain,
    project_allows_order_lookup,
    save_store_connection,
)
from tests.bigcommerce_helpers import HASH, STORE_URL, TOKEN, FakeBigCommerce, credentials, make_client

EMAIL = "customer.one@example.test"
SNEAKER_BLACK_8, SNEAKER_BLACK_9, SNEAKER_WHITE_8 = "101:1", "101:2", "101:3"


def adapter(fake=None, **kwargs):
    fake = fake or FakeBigCommerce()
    return BigCommerceAdapter(make_client(fake), **kwargs), fake


def add(variant, quantity=1):
    return CartChange(op="add", variant_id=variant, quantity=quantity)


# ---------------------------------------------------------------- the client


def test_every_request_goes_to_the_stores_api_address_with_the_token_in_the_header_only():
    shop, fake = adapter()
    shop.search_products(SearchCriteria(query="shoes"))
    for request in fake.requests:
        assert request["url"].startswith(f"https://api.bigcommerce.com/stores/{HASH}/")
        assert request["headers"]["x-auth-token"] == TOKEN
        assert TOKEN not in request["url"] and TOKEN not in json.dumps(request["body"])
    assert TOKEN not in repr(make_client()) and HASH in repr(make_client())


@pytest.mark.parametrize("bad", ["", "ab", "has space", "UPPER_case!", "a" * 21, "../x", "abc/def", "abc.def", "abc@evil"])
def test_a_bad_store_hash_never_becomes_a_url(bad):
    with pytest.raises(StoreConnectionError):
        normalise_shop_domain("bigcommerce", bad)
    with pytest.raises(StoreConnectionError):
        make_client(creds=credentials(store_hash=bad))


def test_a_shopify_credential_is_refused_by_the_bigcommerce_client():
    from app.commerce.bigcommerce.client import BigCommerceClient
    from app.stores.connections import StoreCredentials

    with pytest.raises(StoreUnavailableError):
        BigCommerceClient(StoreCredentials(uuid.uuid4(), "shopify", "x.myshopify.com", "storefront_private", "t"))


def test_a_rejected_token_is_an_authentication_error_without_the_stores_words():
    fake = FakeBigCommerce()
    fake.script = [httpx2.Response(401, json={"title": "secret store words"})]
    with pytest.raises(StoreAuthenticationError) as raised:
        adapter(fake)[0].get_product("101")
    assert "secret" not in str(raised.value)


def test_trouble_on_the_stores_side_is_unavailable_and_one_retry_is_made_for_busy():
    fake = FakeBigCommerce()
    fake.script = [httpx2.Response(429, headers={"X-Rate-Limit-Time-Reset-Ms": "50"})]
    assert adapter(fake)[0].get_product("101") is not None  # the second attempt worked
    for status in (500, 503):
        down = FakeBigCommerce()
        down.script = [httpx2.Response(status)] * 3
        with pytest.raises(StoreUnavailableError):
            adapter(down)[0].get_product("101")


def test_redirects_and_unreadable_answers_are_refused():
    for response in (httpx2.Response(302, headers={"Location": "https://evil.example.test/"}), httpx2.Response(200, content=b"<html>")):
        fake = FakeBigCommerce()
        fake.script = [response]
        with pytest.raises(StoreUnavailableError):
            adapter(fake)[0].get_product("101")
        assert len(fake.requests) == 1  # never followed


# ---------------------------------------------------------------- products


def test_search_maps_products_the_way_the_agent_expects():
    shop, _ = adapter()
    result = shop.search_products(SearchCriteria(query="sneakers"))
    product = result.products[0]
    assert (product.id, product.title, product.price_display, product.in_stock) == ("101", "UrbanStride Canvas Sneakers", "₹1,799", True)
    assert product.url == f"{STORE_URL}/urbanstride-canvas-sneakers/" and product.image_url.startswith("https://")


def test_price_sorting_and_filters_are_sent_and_double_checked():
    shop, fake = adapter()
    cheap = shop.search_products(SearchCriteria(sort="price_asc", max_price_minor=200000))
    assert [p.price_from_minor for p in cheap.products] == sorted(p.price_from_minor for p in cheap.products)
    assert all(p.price_from_minor <= 200000 for p in cheap.products)
    sent = fake.requests[-1]["params"]
    assert sent["sort"] == "price" and sent["direction"] == "asc" and sent["price:max"] == "2000.00"


def test_the_search_text_is_cleaned_and_bounded():
    shop, fake = adapter()
    shop.search_products(SearchCriteria(query="x" * 500 + " " + " ".join(["word"] * 30)))
    assert len(fake.requests[-1]["params"]["keyword"]) < 400 and len(fake.requests[-1]["params"]["keyword"].split()) <= 8


def test_descriptions_are_plain_text_and_hidden_products_are_invisible():
    shop, fake = adapter()
    assert shop.get_product("101").description == "A great product."
    fake.products[101]["is_visible"] = False
    assert shop.get_product("101") is None
    assert shop.search_products(SearchCriteria(query="sneakers")).products == []


@pytest.mark.parametrize("bad", ["101/variants", "../v2/store", "abc", "", "101 ", "1" * 13, "101?x=1"])
def test_a_product_id_that_is_not_a_number_never_reaches_the_store(bad):
    shop, fake = adapter()
    assert shop.get_product(bad) is None
    assert fake.requests == []


def test_variants_have_composite_ids_options_and_stock_states():
    shop, _ = adapter()
    variants = {v.id: v for v in shop.get_product("101").variants}
    assert variants[SNEAKER_BLACK_8].options == {"color": "Black", "size": "8"} and variants[SNEAKER_BLACK_8].in_stock
    assert variants[SNEAKER_BLACK_9].low_stock and not variants[SNEAKER_WHITE_8].in_stock


def test_exact_stock_counts_only_when_the_store_allows_showing_them():
    hidden, _ = adapter()
    shown, _ = adapter(expose_quantities=True)
    assert hidden.get_product("101").variants[0].quantity is None
    assert shown.get_product("101").variants[0].quantity == 10


def test_inventory_answers_for_one_size():
    shop, _ = adapter()
    info = shop.check_inventory("101", {"size": "8", "color": "White"})
    assert info.in_stock is False and [v.id for v in info.variants] == [SNEAKER_WHITE_8]


def test_the_adapters_declaration_is_consistent():
    shop, _ = adapter()
    assert capability_problems(shop) == []


# ---------------------------------------------------------------- orders


def test_orders_need_the_number_and_the_billing_contact():
    shop, fake = adapter()
    order = shop.find_order("#1001", "9000000001")
    assert order.number == "1001" and order.total_display == "₹3,598" and order.fulfilment == "fulfilled" and order.payment == "paid"
    assert order.lines[0].quantity == 2 and order.shipments[0].tracking_number == "EX123456789" and order.shipments[0].status == "unknown"
    text = order.model_dump_json()
    assert EMAIL not in text and "90000" not in text and "Private" not in text and "Road" not in text  # no personal details
    assert shop.find_order("1001", "someone@else.test") is None and shop.find_order("1002", EMAIL) is None


@pytest.mark.parametrize("bad", ["../v2/store", "1001/products", "abc", "1001; drop", "", "#", "1" * 13])
def test_an_order_number_that_is_not_digits_never_reaches_the_store(bad):
    shop, fake = adapter()
    assert shop.find_order(bad, EMAIL) is None and shop.get_order(bad) is None
    assert fake.requests == []


def test_deleted_and_unknown_orders_look_the_same_as_a_wrong_contact():
    shop, fake = adapter()
    fake.orders["1002"]["is_deleted"] = True
    assert shop.find_order("1002", "customer.two@example.test") is None and shop.find_order("5555", EMAIL) is None


def test_the_contact_is_never_sent_to_the_store():
    shop, fake = adapter()
    shop.find_order("1001", EMAIL)
    assert all(EMAIL not in r["url"] and EMAIL not in json.dumps(r["body"]) for r in fake.requests)


@pytest.mark.parametrize(
    "status_id, fulfilment, cancelled",
    [(2, "fulfilled", False), (10, "fulfilled", False), (3, "partial", False), (11, "unfulfilled", False), (5, "unfulfilled", True), (1, "unfulfilled", False)],
)
def test_order_statuses_map_honestly(status_id, fulfilment, cancelled):
    shop, fake = adapter()
    fake.orders["1001"]["status_id"] = status_id
    order = shop.get_order("1001")
    assert order.fulfilment == fulfilment and order.cancelled is cancelled


def test_refunds_and_an_order_without_shipments():
    shop, fake = adapter()
    fake.orders["1002"]["status_id"] = 4
    refunded = shop.get_order("1002")
    assert refunded.payment == "refunded" and refunded.shipments == []


def test_an_unreadable_order_is_an_error_not_a_shorter_order():
    shop, fake = adapter()
    fake.orders["1001"]["total_inc_tax"] = "not money"
    with pytest.raises(StoreUnavailableError):
        shop.get_order("1001")
    fake.orders["1001"]["total_inc_tax"] = "10"
    fake.orders["1001"]["date_created"] = "yesterday-ish"
    with pytest.raises(StoreUnavailableError):
        shop.get_order("1001")


def test_a_hostile_tracking_link_is_dropped():
    shop, fake = adapter()
    fake.shipments["1001"][0]["tracking_link"] = "javascript:alert(1)"
    assert shop.get_order("1001").shipments[0].tracking_url is None


# ---------------------------------------------------------------- carts


def test_a_cart_is_created_changed_and_emptied():
    shop, fake = adapter()
    cart = shop.create_cart([add(SNEAKER_BLACK_8, 2)])
    assert cart.total_quantity == 2 and cart.checkout_url.startswith(STORE_URL) and cart.lines[0].variant_id == SNEAKER_BLACK_8
    assert cart.subtotal_display == "₹3,598"
    line = cart.lines[0].line_id
    assert shop.change_cart(cart.id, [CartChange(op="set_quantity", line_id=line, quantity=3)]).total_quantity == 3
    emptied = shop.change_cart(cart.id, [CartChange(op="remove", line_id=line)])
    assert emptied.lines == [] and emptied.checkout_url is None
    assert shop.get_cart(cart.id) is None  # BigCommerce deletes a cart whose last item is gone


def test_the_checkout_link_is_asked_for_when_the_cart_answer_lacks_it():
    shop, fake = adapter()
    fake.include_redirect_urls = False
    cart = shop.create_cart([add(SNEAKER_BLACK_8)])
    assert cart.checkout_url.startswith(STORE_URL) and any(r["path"].endswith("redirect_urls") for r in fake.requests)


def test_bad_changes_are_refused_before_the_store_is_touched():
    shop, fake = adapter()
    cart = shop.create_cart([add(SNEAKER_BLACK_8)])
    before = len([r for r in fake.requests if r["method"] != "GET"])
    for bad in (
        [add("not-a-variant")], [add("101:999")], [add("999:1")], [add(SNEAKER_WHITE_8)],  # unknown, unknown, unknown, sold out
        [add(SNEAKER_BLACK_9, 3)],  # only 2 left
        [add(SNEAKER_BLACK_8, 20)],  # 21 in the cart
        [CartChange(op="remove", line_id=str(uuid.uuid4()))],
    ):
        with pytest.raises(CartRefusedError):
            shop.change_cart(cart.id, bad)
    assert len([r for r in fake.requests if r["method"] != "GET"]) == before


def test_a_new_cart_needs_a_valid_stocked_item():
    shop, fake = adapter()
    for bad in ([add(SNEAKER_WHITE_8)], [add("x:y")], [CartChange(op="remove", line_id=str(uuid.uuid4()))], []):
        with pytest.raises(CartRefusedError):
            shop.create_cart(bad)
    assert fake.carts == {}


def test_the_stores_refusal_is_reported_without_its_words():
    shop, fake = adapter()
    cart = shop.create_cart([add(SNEAKER_BLACK_8)])
    fake.refuse_cart_changes = True
    with pytest.raises(CartRefusedError) as raised:
        shop.change_cart(cart.id, [add(SNEAKER_BLACK_8)])
    assert "secret" not in str(raised.value)


def test_a_cart_id_that_is_not_a_cart_id_never_reaches_the_store():
    shop, fake = adapter()
    assert shop.get_cart("../../v2/store") is None and fake.requests == []
    with pytest.raises(CartNotFoundError):
        shop.change_cart("../../v2/store", [CartChange(op="remove", line_id="x")])
    assert shop.get_cart(str(uuid.uuid4())) is None


def test_an_unreadable_cart_is_an_error_not_a_shorter_cart():
    from app.commerce.bigcommerce.mapping import map_cart

    good = {"id": "c", "currency": {"code": "INR"}, "line_items": {"physical_items": [
        {"id": "l", "product_id": 1, "variant_id": 2, "name": "A", "quantity": 1, "sale_price": 10, "list_price": 10}]}}
    assert map_cart(good, "https://x.example.test/c").total_quantity == 1
    bad = {**good, "line_items": {"physical_items": [{"id": "l", "product_id": 1, "variant_id": 2, "name": "A", "quantity": 1}]}}
    with pytest.raises(ValueError):
        map_cart(bad, None)
    with pytest.raises(ValueError):
        map_cart({**good, "currency": {}}, None)


def test_a_discount_is_what_the_cart_shows():
    from app.commerce.bigcommerce.mapping import map_cart

    cart = map_cart({"id": "c", "currency": {"code": "INR"}, "line_items": {"physical_items": [
        {"id": "l", "product_id": 1, "variant_id": 2, "name": "A", "quantity": 2, "list_price": 100, "sale_price": 80}]}}, "https://x.example.test/c")
    assert cart.lines[0].unit_price_minor == 8000


# ---------------------------------------------------------------- connections


@pytest.fixture
def db() -> Iterator[Session]:
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()


def test_a_bigcommerce_connection_is_sealed_with_its_store_and_cannot_be_moved(db):
    cipher = TokenCipher(Fernet.generate_key().decode())
    mine, other = create_project(db, "BC Mine"), create_project(db, "BC Other")
    save_store_connection(db, cipher, project_id=mine.id, platform="bigcommerce", shop_domain="  MyHash123 ", token_kind="api_account", token=TOKEN)
    credentials_ = load_store_credentials(db, cipher, project_id=mine.id)
    assert (credentials_.platform, credentials_.shop_domain, credentials_.token) == ("bigcommerce", "myhash123", TOKEN)
    assert TOKEN not in repr(credentials_) and load_store_credentials(db, cipher, project_id=other.id) is None
    from app.models import StoreConnection
    from sqlalchemy import select

    row = db.scalar(select(StoreConnection).where(StoreConnection.project_id == mine.id))
    assert TOKEN not in row.encrypted_token
    row.shop_domain = "otherhash99"  # the sealed token is bound to its store: moving the row breaks it
    db.flush()
    with pytest.raises(SecretsError):
        load_store_credentials(db, cipher, project_id=mine.id)


def test_one_bigcommerce_store_cannot_feed_two_projects(db):
    from app.stores.connections import StoreAlreadyConnectedError

    cipher = TokenCipher(Fernet.generate_key().decode())
    one, two = create_project(db, "BC One"), create_project(db, "BC Two")
    save_store_connection(db, cipher, project_id=one.id, platform="bigcommerce", shop_domain="sharedhash", token_kind="api_account", token=TOKEN)
    with pytest.raises(StoreAlreadyConnectedError):
        save_store_connection(db, cipher, project_id=two.id, platform="bigcommerce", shop_domain="sharedhash", token_kind="api_account", token=TOKEN)


def test_a_bigcommerce_project_can_read_orders_without_a_second_token(db):
    cipher = TokenCipher(Fernet.generate_key().decode())
    project = create_project(db, "BC Orders")
    assert not project_allows_order_lookup(db, project.id)
    save_store_connection(db, cipher, project_id=project.id, platform="bigcommerce", shop_domain="ordershash", token_kind="api_account", token=TOKEN)
    assert project_allows_order_lookup(db, project.id)


def test_the_factory_builds_the_bigcommerce_adapter_for_a_bigcommerce_connection(db, monkeypatch):
    from app.commerce import factory
    from app.config import settings

    cipher = TokenCipher(Fernet.generate_key().decode())
    project = create_project(db, "BC Factory")
    save_store_connection(db, cipher, project_id=project.id, platform="bigcommerce", shop_domain="factoryhash", token_kind="api_account", token=TOKEN)
    db.commit()
    monkeypatch.setattr(settings, "commerce_use_real_store", True)
    try:
        built = factory.get_commerce_adapter(project.id, session_factory=lambda: db, cipher_factory=lambda: cipher)
    finally:
        db.query(__import__("app.models", fromlist=["StoreConnection"]).StoreConnection).filter_by(project_id=project.id).delete()
        db.commit()
    assert isinstance(built, BigCommerceAdapter)
