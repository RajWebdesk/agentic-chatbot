"""Phase 9, step 7 (tasks 9.2 and 9.5; D-085): the Magento adapter, its address safety rules and connection rules, against a fake store."""

import json
import uuid
from collections.abc import Iterator
from datetime import datetime, timezone

import httpx2
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.commerce.adapter import (
    Capability,
    StoreAuthenticationError,
    StoreUnavailableError,
    UnsupportedCapabilityError,
    capability_problems,
    cart_reader,
    cart_writer,
)
from app.commerce.magento import mapping
from app.commerce.magento.adapter import MagentoAdapter
from app.commerce.magento.network import is_public_address, is_valid_magento_host, pinned_address
from app.commerce.models import SearchCriteria
from app.config import settings
from app.db import engine, get_db
from app.main import app
from app.models import StoreConnection
from app.projects import create_project
from app.routers.store import get_magento_verifier
from app.security.crypto import TokenCipher
from app.stores.connections import StoreConnectionError, load_store_credentials, normalise_shop_domain, project_allows_order_lookup, save_store_connection
from tests.magento_helpers import HOST, PUBLIC_IP, TOKEN, FakeMagento, credentials, make_client, public_resolver

EMAIL = "customer.one@example.test"


def adapter(fake=None, **kwargs):
    fake = fake or FakeMagento()
    return MagentoAdapter(make_client(fake), **kwargs), fake


# ---------------------------------------------------------------- which addresses are allowed


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "127.1.2.3", "10.0.0.5", "192.168.1.1", "172.16.0.1", "172.31.255.255", "169.254.169.254", "100.64.0.1", "0.0.0.0",
     "224.0.0.1", "255.255.255.255", "192.0.0.1", "198.18.0.1", "::1", "::", "fe80::1", "fc00::1", "fd12:3456::1", "ff02::1",
     "::ffff:10.0.0.1", "::ffff:127.0.0.1", "64:ff9b::a00:1", "2002:a00:1::", "not-an-address", ""],
)
def test_internal_and_special_addresses_are_never_public(address):
    assert not is_public_address(address)


@pytest.mark.parametrize("address", ["93.184.216.34", "8.8.8.8", "1.1.1.1", "2606:2800:220:1:248:1893:25c8:1946", "::ffff:8.8.8.8"])
def test_ordinary_internet_addresses_are_public(address):
    assert is_public_address(address)


@pytest.mark.parametrize(
    "host",
    ["shop.example.com", "a-b.shop.example.co.uk", "magento-shop.example.test", "s1.eu.example.shop", "x" * 63 + ".example.com"],
)
def test_plain_host_names_are_accepted(host):
    assert is_valid_magento_host(host) and normalise_shop_domain("magento", f"  {host.upper()} ") == host


@pytest.mark.parametrize(
    "host",
    ["", "localhost", "shop", "93.184.216.34", "10.0.0.1", "shop.local", "db.internal", "a.b.localhost", "router.lan", "shop.corp",
     "shop.example.com:443", "shop.example.com/x", "shop.example.com?x=1", "user@shop.example.com", "https://shop.example.com", "shop.example.com.",
     "shop_example.com", "-a.example.com", "a-.example.com", "shop.123", "shop.example.123", "x" * 64 + ".example.com", ("a." * 130) + "com",
     "sh op.example.com", "shöp.example.com", "[::1]", "0x7f.0.0.1", "shop..example.com", ".example.com"],
)
def test_anything_that_is_not_a_plain_public_host_name_is_refused(host):
    assert not is_valid_magento_host(host)
    with pytest.raises(StoreConnectionError):
        normalise_shop_domain("magento", host)
    with pytest.raises(StoreUnavailableError):
        make_client(creds=credentials(host=host))


def test_a_trailing_newline_is_not_part_of_a_host_name():
    assert not is_valid_magento_host("shop.example.com\n") and not is_valid_magento_host("shop.example.com\t")
    assert normalise_shop_domain("magento", "shop.example.com\n") == "shop.example.com"  # surrounding spaces are trimmed first


def test_one_bad_answer_among_good_ones_refuses_the_whole_store():
    for answers in (["10.0.0.5"], [PUBLIC_IP, "169.254.169.254"], ["::1", PUBLIC_IP], []):
        with pytest.raises(StoreUnavailableError):
            pinned_address(HOST, lambda h, a=answers: a)


def test_a_public_ipv4_address_is_preferred():
    assert pinned_address(HOST, lambda h: ["2606:2800:220:1:248:1893:25c8:1946", PUBLIC_IP]) == PUBLIC_IP


# ---------------------------------------------------------------- the client


def test_the_request_goes_to_the_resolved_address_with_the_stores_name_only_in_the_headers():
    shop, fake = adapter()
    shop.search_products(SearchCriteria(query="shoes"))
    for request in fake.requests:
        assert request["url"].startswith(f"https://{PUBLIC_IP}/rest/V1/") and HOST not in request["url"]
        assert request["host_header"] == HOST and request["sni"] == HOST
        assert request["headers"]["authorization"] == f"Bearer {TOKEN}"
        assert TOKEN not in request["url"]
    assert TOKEN not in repr(make_client()) and HOST in repr(make_client())


def test_an_ipv6_address_is_written_in_brackets():
    fake = FakeMagento()
    client = make_client(fake, resolver=lambda h: ["2606:2800:220:1:248:1893:25c8:1946"])
    client.get("store/storeConfigs")
    assert fake.requests[0]["url"].startswith("https://[2606:2800:220:1:248:1893:25c8:1946]/rest/V1/")


def test_a_store_that_resolves_to_an_internal_address_is_never_contacted():
    fake = FakeMagento()
    for answers in (["10.0.0.5"], ["169.254.169.254"], ["127.0.0.1"], ["::1"]):
        with pytest.raises(StoreUnavailableError):
            make_client(fake, resolver=lambda h, a=answers: a).get("store/storeConfigs")
    assert fake.requests == []


def test_the_name_is_resolved_again_for_every_request_so_it_cannot_be_switched_afterwards():
    fake, answers = FakeMagento(), [[PUBLIC_IP], ["10.0.0.5"]]
    client = make_client(fake, resolver=lambda h: answers.pop(0))
    client.get("store/storeConfigs")
    with pytest.raises(StoreUnavailableError):
        client.get("store/storeConfigs")  # the name now points inside our network
    assert len(fake.requests) == 1


def test_a_name_that_cannot_be_found_is_unavailable():
    from app.commerce.magento.network import system_resolver

    with pytest.raises(StoreUnavailableError):
        system_resolver("this-name-does-not-exist.invalid")


def test_a_shopify_credential_is_refused_by_the_magento_client():
    from app.commerce.magento.client import MagentoClient
    from app.stores.connections import StoreCredentials

    with pytest.raises(StoreUnavailableError):
        MagentoClient(StoreCredentials(uuid.uuid4(), "shopify", "x.myshopify.com", "storefront_private", "t"))


def test_a_rejected_token_is_an_authentication_error_without_the_stores_words():
    fake = FakeMagento()
    fake.script = [httpx2.Response(401, json={"message": "secret store words"})]
    with pytest.raises(StoreAuthenticationError) as raised:
        adapter(fake)[0].get_product("UST-SNEAKER")
    assert "secret" not in str(raised.value)


def test_trouble_on_the_stores_side_is_unavailable_and_one_retry_is_made_for_busy():
    fake = FakeMagento()
    fake.script = [httpx2.Response(503)]
    assert adapter(fake)[0].get_product("UST-SNEAKER") is not None
    for status in (500, 503):
        down = FakeMagento()
        down.script = [httpx2.Response(status)] * 3
        with pytest.raises(StoreUnavailableError):
            adapter(down)[0].get_product("UST-SNEAKER")


def test_redirects_and_unreadable_answers_are_refused():
    for response in (httpx2.Response(302, headers={"Location": "https://169.254.169.254/"}), httpx2.Response(200, content=b"<html>")):
        fake = FakeMagento()
        fake.script = [response]
        with pytest.raises(StoreUnavailableError):
            adapter(fake)[0].get_product("UST-SNEAKER")
        assert len(fake.requests) == 1  # never followed


def test_an_oversize_answer_is_refused(monkeypatch):
    monkeypatch.setattr(settings, "shopify_max_response_bytes", 100)
    fake = FakeMagento()
    with pytest.raises(StoreUnavailableError):
        adapter(fake)[0].get_product("UST-SNEAKER")


# ---------------------------------------------------------------- products


def test_search_maps_products_the_way_the_agent_expects():
    shop, _ = adapter()
    found = shop.search_products(SearchCriteria(query="sneakers"))
    product = found.products[0]
    assert (product.id, product.title, product.price_display, product.in_stock) == ("UST-SNEAKER", "UrbanStride Canvas Sneakers", "₹1,799", True)
    assert product.url == f"https://{HOST}/catalog/product/view/id/201" and product.image_url == f"https://{HOST}/media/catalog/product/u/s/ust-sneaker.jpg"
    assert product.short_description == "Great."


def test_search_asks_for_enabled_visible_simple_and_configurable_products_and_each_word():
    shop, fake = adapter()
    shop.search_products(SearchCriteria(query="canvas sneakers"))
    params = fake.requests[-1]["params"]
    values = set(params.values())
    assert {"status", "visibility", "type_id", "name", "%canvas%", "%sneakers%", "2,3,4", "simple,configurable"} <= values
    assert params["searchCriteria[pageSize]"] == "10"


def test_a_percent_sign_in_the_search_text_is_not_a_wildcard():
    shop, fake = adapter()
    shop.search_products(SearchCriteria(query="100%"))
    assert "%100%" in fake.requests[-1]["params"].values() and "%%" not in "".join(fake.requests[-1]["params"].values())


def test_price_limits_and_stock_are_applied_to_every_result_here():
    shop, _ = adapter()
    cheap = shop.search_products(SearchCriteria(max_price_minor=200000))
    assert {p.id for p in cheap.products} == {"UST-SNEAKER", "FLEXI-SLIP"}
    dear = shop.search_products(SearchCriteria(min_price_minor=300000))
    assert [p.id for p in dear.products] == ["TRAIL-RUN"]


def test_a_configurable_product_takes_its_price_and_stock_from_its_children():
    shop, fake = adapter()
    product = shop.get_product("TRAIL-RUN")
    assert [(v.id, v.price_minor, v.in_stock) for v in product.variants] == [("TRAIL-RUN-BLUE-9", 349900, True), ("TRAIL-RUN-BLUE-10", 349900, False)]
    assert product.price_display == "₹3,499" and product.in_stock
    assert any(r["path"] == "configurable-products/TRAIL-RUN/children" for r in fake.requests)


def test_hidden_disabled_and_stockless_products_are_invisible_or_omitted():
    shop, fake = adapter()
    fake.catalogue[0]["status"] = 2
    assert shop.get_product("UST-SNEAKER") is None
    fake.catalogue[1]["visibility"] = 1
    assert shop.get_product("FLEXI-SLIP") is None
    ids = [p.id for p in shop.search_products(SearchCriteria()).products]
    assert "UST-SNEAKER" not in ids and "FLEXI-SLIP" not in ids
    fake.catalogue[2]["type_id"] = "simple"  # a product whose stock the store does not state is never claimed to be in stock
    assert adapter(fake)[0].get_product("TRAIL-RUN") is None


@pytest.mark.parametrize("bad", ["../v1/store", "a/b", "UST SNEAKER", "UST-SNEAKER?x=1", "", "a" * 65, "UST\nSNEAKER", "ü"])
def test_a_sku_that_is_not_a_sku_never_reaches_the_store(bad):
    shop, fake = adapter()
    assert shop.get_product(bad) is None and shop.check_inventory(bad) is None
    assert fake.requests == []


def test_a_special_price_applies_only_inside_its_dates():
    base = {"price": 100.0, "custom_attributes": [{"attribute_code": "special_price", "value": "80"}]}
    now = datetime(2026, 12, 12, tzinfo=timezone.utc)
    assert mapping.effective_price(base, now) == 8000
    dated = lambda a, b: {**base, "custom_attributes": base["custom_attributes"] + [{"attribute_code": "special_from_date", "value": a}, {"attribute_code": "special_to_date", "value": b}]}  # noqa: E731
    assert mapping.effective_price(dated("2026-12-01 00:00:00", "2026-12-31 00:00:00"), now) == 8000
    assert mapping.effective_price(dated("2027-01-01 00:00:00", "2027-02-01 00:00:00"), now) == 10000
    assert mapping.effective_price(dated("2026-01-01 00:00:00", "2026-02-01 00:00:00"), now) == 10000
    assert mapping.effective_price({**base, "custom_attributes": [{"attribute_code": "special_price", "value": "120"}]}, now) == 10000  # never dearer
    assert mapping.effective_price({"price": "oops"}, now) is None


def test_descriptions_are_plain_text():
    shop, _ = adapter()
    assert shop.get_product("UST-SNEAKER").description == "A great product."


def test_exact_stock_counts_only_when_the_store_allows_showing_them():
    hidden, _ = adapter()
    shown, _ = adapter(expose_quantities=True)
    assert hidden.get_product("UST-SNEAKER").variants[0].quantity is None
    assert shown.get_product("UST-SNEAKER").variants[0].quantity == 10
    assert Capability.EXACT_STOCK_QUANTITIES in shown.capabilities and Capability.EXACT_STOCK_QUANTITIES not in hidden.capabilities


def test_low_stock_and_unmanaged_stock():
    shop, fake = adapter()
    assert shop.get_product("FLEXI-SLIP").variants[0].low_stock
    fake.catalogue[0]["extension_attributes"] = {"stock_item": {"qty": 0, "is_in_stock": True, "manage_stock": False}}
    variant = shop.get_product("UST-SNEAKER").variants[0]
    assert variant.in_stock and variant.quantity is None  # the store does not count this product
    fake.catalogue[0]["extension_attributes"] = {"stock_item": {"qty": 0, "is_in_stock": True, "manage_stock": True}}
    assert not adapter(fake)[0].get_product("UST-SNEAKER").variants[0].in_stock  # counted as none left


def test_inventory_looks_for_the_wanted_option_in_the_variants_name():
    shop, _ = adapter()
    info = shop.check_inventory("TRAIL-RUN", {"size": "10"})
    assert info.in_stock is False and [v.id for v in info.variants] == ["TRAIL-RUN-BLUE-10"]
    assert shop.check_inventory("TRAIL-RUN", {"size": "9"}).in_stock is True
    assert shop.check_inventory("TRAIL-RUN", {"size": "42"}).variants == []


def test_an_unreadable_store_detail_or_search_answer_is_an_error():
    for script in ([httpx2.Response(200, json={"nope": 1})], [httpx2.Response(404)]):
        fake = FakeMagento()
        fake.script = script
        with pytest.raises(StoreUnavailableError):
            adapter(fake)[0].search_products(SearchCriteria())


def test_the_declaration_is_consistent_and_carts_are_honestly_absent():
    shop, _ = adapter()
    assert capability_problems(shop) == []
    for capability in (Capability.CART_READ, Capability.CART_WRITE, Capability.PRICE_SORTING, Capability.RETURN_ELIGIBILITY):
        assert capability not in shop.capabilities
    for getter in (cart_reader, cart_writer):
        with pytest.raises(UnsupportedCapabilityError):
            getter(shop)


# ---------------------------------------------------------------- orders


def test_orders_need_the_number_and_the_billing_contact():
    shop, fake = adapter()
    order = shop.find_order("#1001", "9000000001")
    assert order.number == "1001" and order.total_display == "₹3,598" and order.fulfilment == "fulfilled" and order.payment == "paid"
    assert [(line.title, line.quantity) for line in order.lines] == [("Trail Runner Shoes", 2)]  # the child row repeating it is dropped
    assert order.shipments[0].tracking_number == "EX123456789" and order.shipments[0].carrier == "Example Courier" and order.shipments[0].tracking_url is None
    text = order.model_dump_json()
    assert EMAIL not in text and "90000" not in text and "Private" not in text and "Road" not in text
    assert shop.find_order("1001", "someone@else.test") is None and shop.find_order("1002", EMAIL) is None and shop.find_order("9999", EMAIL) is None


@pytest.mark.parametrize("bad", ["../v1/store", "1001/x", "1001; drop", "", "#", "1" * 33, "10 01", "1001\n2", "ü"])
def test_an_order_number_with_odd_characters_never_reaches_the_store(bad):
    shop, fake = adapter()
    assert shop.find_order(bad, EMAIL) is None and shop.get_order(bad) is None
    assert fake.requests == []


def test_a_loosely_matching_answer_is_not_a_match():
    shop, fake = adapter()
    fake.script = [httpx2.Response(200, json={"items": [fake.orders["1002"]], "total_count": 1})]
    assert shop.get_order("1001") is None


def test_the_contact_is_never_sent_to_the_store():
    shop, fake = adapter()
    shop.find_order("1001", EMAIL)
    assert all(EMAIL not in r["url"] for r in fake.requests)


def test_a_pending_order_and_its_states():
    shop, fake = adapter()
    pending = shop.get_order("1002")
    assert (pending.fulfilment, pending.payment, pending.cancelled, pending.shipments) == ("unfulfilled", "pending", False, [])
    fake.orders["1002"].update(status="canceled", state="canceled")
    assert (shop.get_order("1002").cancelled, shop.get_order("1002").payment) == (True, "voided")
    fake.orders["1001"].update(total_refunded=3598.0, status="closed", state="closed")
    assert shop.get_order("1001").payment == "refunded"
    fake.orders["1001"].update(total_refunded=100.0)
    assert shop.get_order("1001").payment == "partially_refunded"
    fake.orders["1002"].update(status="processing", state="processing", total_paid=1299.0)
    item = fake.orders["1002"]["items"][0]
    item["qty_shipped"] = 0
    assert shop.get_order("1002").fulfilment == "unfulfilled" and shop.get_order("1002").payment == "paid"
    fake.orders["1002"]["items"] = [{**item, "qty_ordered": 2, "qty_shipped": 1}]
    assert shop.get_order("1002").fulfilment == "partial"


def test_an_unreadable_order_is_an_error_not_a_shorter_order():
    shop, fake = adapter()
    for key, value in (("grand_total", "not money"), ("created_at", "yesterday-ish"), ("order_currency_code", "rupees")):
        broken = FakeMagento()
        broken.orders["1001"][key] = value
        with pytest.raises(StoreUnavailableError):
            adapter(broken)[0].get_order("1001")


def test_a_failing_shipment_lookup_is_an_error_not_an_order_without_shipments():
    shop, fake = adapter()
    fake.script = [httpx2.Response(200, json={"items": [fake.orders["1001"]], "total_count": 1}), httpx2.Response(500)]
    with pytest.raises(StoreUnavailableError):
        shop.get_order("1001")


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


def test_a_magento_connection_is_sealed_with_its_host_and_cannot_be_moved(db):
    cipher = TokenCipher(Fernet.generate_key().decode())
    mine, other = create_project(db, "MG Mine"), create_project(db, "MG Other")
    save_store_connection(db, cipher, project_id=mine.id, platform="magento", shop_domain="  Shop.Example.COM ", token_kind="integration_token", token=TOKEN)
    opened = load_store_credentials(db, cipher, project_id=mine.id)
    assert (opened.platform, opened.shop_domain, opened.token) == ("magento", "shop.example.com", TOKEN)
    assert TOKEN not in repr(opened) and load_store_credentials(db, cipher, project_id=other.id) is None
    row = db.scalar(select(StoreConnection).where(StoreConnection.project_id == mine.id))
    assert TOKEN not in row.encrypted_token
    row.shop_domain = "evil.example.com"  # the sealed token is bound to its host: moving the row breaks it
    db.flush()
    from app.security.crypto import SecretsError

    with pytest.raises(SecretsError):
        load_store_credentials(db, cipher, project_id=mine.id)


def test_the_database_itself_refuses_a_magento_address_that_is_not_a_host_name(db):
    project = create_project(db, "MG Db")
    for bad in ("10.0.0.5", "localhost", "shop.example.com:8080", "shop.example.com/x", "https://shop.example.com"):
        db.add(StoreConnection(project_id=project.id, platform="magento", shop_domain=bad, token_kind="integration_token", encrypted_token="x", key_version=1))
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()
        project = db.get(type(project), project.id) or create_project(db, "MG Db again")


def test_one_magento_store_cannot_feed_two_projects(db):
    from app.stores.connections import StoreAlreadyConnectedError

    cipher = TokenCipher(Fernet.generate_key().decode())
    one, two = create_project(db, "MG One"), create_project(db, "MG Two")
    save_store_connection(db, cipher, project_id=one.id, platform="magento", shop_domain="shared.example.com", token_kind="integration_token", token=TOKEN)
    with pytest.raises(StoreAlreadyConnectedError):
        save_store_connection(db, cipher, project_id=two.id, platform="magento", shop_domain="shared.example.com", token_kind="integration_token", token=TOKEN)


def test_a_magento_project_can_read_orders_without_a_second_token(db):
    cipher = TokenCipher(Fernet.generate_key().decode())
    project = create_project(db, "MG Orders")
    assert not project_allows_order_lookup(db, project.id)
    save_store_connection(db, cipher, project_id=project.id, platform="magento", shop_domain="orders.example.com", token_kind="integration_token", token=TOKEN)
    assert project_allows_order_lookup(db, project.id)


def test_the_factory_builds_the_magento_adapter_for_a_magento_connection(db, monkeypatch):
    from app.commerce import factory

    cipher = TokenCipher(Fernet.generate_key().decode())
    project = create_project(db, "MG Factory")
    save_store_connection(db, cipher, project_id=project.id, platform="magento", shop_domain="factory.example.com", token_kind="integration_token", token=TOKEN)
    monkeypatch.setattr(settings, "commerce_use_real_store", True)
    built = factory.get_commerce_adapter(project.id, session_factory=lambda: db, cipher_factory=lambda: cipher)
    assert isinstance(built, MagentoAdapter)
    assert not factory.supports(built, Capability.CART_WRITE)


# ---------------------------------------------------------------- the dashboard route


class Verifier:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def __call__(self, project_id, host, token):
        self.calls.append((project_id, host, token))
        return host


@pytest.fixture
def api(db, monkeypatch) -> Iterator[tuple[TestClient, Verifier]]:
    monkeypatch.setattr(settings, "token_encryption_key", SecretStr(Fernet.generate_key().decode()))
    verifier = Verifier()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_magento_verifier] = lambda: verifier
    try:
        yield TestClient(app), verifier
    finally:
        app.dependency_overrides.clear()


def test_the_dashboard_connects_a_magento_store_and_refuses_unsafe_addresses(api):
    client, verifier = api
    owner = {"X-Dev-User-Id": str(uuid.uuid4())}
    project = client.post("/api/projects", json={"name": "MG Dash"}, headers=owner).json()["id"]
    url = f"/api/projects/{project}/store"
    for bad in ("10.0.0.5", "localhost", "shop.example.com:8443", "shop.example.com/admin", "169.254.169.254"):
        response = client.put(url, json={"platform": "magento", "shop_domain": bad, "token": TOKEN}, headers=owner)
        assert response.status_code == 422, bad
    ok = client.put(url, json={"platform": "magento", "shop_domain": " HTTPS://Shop.Example.com/ ", "token": TOKEN}, headers=owner)
    assert ok.status_code == 200 and ok.json()["platform"] == "magento" and ok.json()["shop_domain"] == "shop.example.com"
    assert TOKEN not in ok.text and TOKEN not in client.get(url, headers=owner).text
    assert [c[1] for c in verifier.calls][-1] == "shop.example.com"
