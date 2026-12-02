"""The Shopify Storefront client (a fake Shopify: no network, no token, no store needed)."""

import json
import logging

import httpx2
import pytest

from app.commerce.adapter import StoreAuthenticationError, StoreUnavailableError
from app.commerce.shopify.client import ShopifyStorefrontClient
from app.config import settings
from shopify_helpers import DOMAIN, TOKEN, FakeShopify, credentials, graphql, make_client

QUERY = "query Probe { shop { name } }"


def test_a_request_goes_to_the_right_address_with_the_token_only_in_a_header():
    fake = FakeShopify()
    fake.script = [graphql({"shop": {"name": "Dev"}})]
    data = make_client(fake).query(QUERY, {"a": 1})

    assert data == {"shop": {"name": "Dev"}}
    sent = fake.requests[0]
    assert sent["url"] == f"https://{DOMAIN}/api/2026-10/graphql.json"
    assert sent["headers"]["shopify-storefront-private-token"] == TOKEN
    assert TOKEN not in sent["raw"] and TOKEN not in sent["url"]  # never in the URL or the body
    assert sent["variables"] == {"a": 1}


def test_the_buyer_ip_header_is_sent_only_when_given():
    fake = FakeShopify()
    fake.script = [graphql({}), graphql({})]
    client = make_client(fake)
    client.query(QUERY)
    client.query(QUERY, buyer_ip="203.0.113.9")
    assert "shopify-storefront-buyer-ip" not in fake.requests[0]["headers"]
    assert fake.requests[1]["headers"]["shopify-storefront-buyer-ip"] == "203.0.113.9"


def test_the_api_version_is_configurable_and_validated():
    fake = FakeShopify()
    fake.script = [graphql({})]
    make_client(fake, api_version="2026-04").query(QUERY)
    assert "/api/2026-04/" in fake.requests[0]["url"]
    for bad in ("2026-4", "latest", "../../admin", "2026-10/x", ""):
        if bad == "":
            continue  # empty means "use the setting"
        with pytest.raises(StoreUnavailableError):
            make_client(FakeShopify(), api_version=bad)


@pytest.mark.parametrize("domain", ["evil.com", "x.myshopify.com.evil.com", "x.myshopify.com/path", "x@evil.com#.myshopify.com"])
def test_a_bad_shop_address_never_becomes_a_url(domain):
    from app.stores.connections import StoreConnectionError

    with pytest.raises((StoreConnectionError, StoreUnavailableError)):
        make_client(FakeShopify(), creds=credentials(domain=domain))


def test_credentials_for_another_platform_are_refused():
    with pytest.raises(StoreUnavailableError):
        make_client(FakeShopify(), creds=credentials(platform="magento"))


def test_the_token_is_hidden_in_repr():
    client = make_client(FakeShopify())
    assert TOKEN not in repr(client) and TOKEN not in str(client)


# --- failures ---


def test_a_redirect_is_refused_and_not_followed():
    fake = FakeShopify()
    fake.script = [httpx2.Response(302, headers={"location": "https://evil.example/steal"})]
    with pytest.raises(StoreUnavailableError):
        make_client(fake).query(QUERY)
    assert len(fake.requests) == 1  # the token was never sent anywhere else


@pytest.mark.parametrize("status", [401, 403])
def test_rejected_credentials_are_reported_as_such(status):
    fake = FakeShopify()
    fake.script = [httpx2.Response(status, json={"errors": "nope"})]
    with pytest.raises(StoreAuthenticationError):
        make_client(fake).query(QUERY)


def test_a_busy_store_is_retried_once_and_then_succeeds():
    waits = []
    fake = FakeShopify()
    fake.script = [httpx2.Response(429, headers={"retry-after": "1"}), graphql({"ok": True})]
    assert make_client(fake, sleep=waits.append).query(QUERY) == {"ok": True}
    assert len(fake.requests) == 2 and waits == [1.0]


def test_the_retry_wait_is_capped():
    waits = []
    fake = FakeShopify()
    fake.script = [httpx2.Response(429, headers={"retry-after": "3600"}), graphql({})]
    make_client(fake, sleep=waits.append).query(QUERY)
    assert waits == [2.0]


@pytest.mark.parametrize("status", [429, 502, 503, 504])
def test_a_store_that_stays_busy_gives_up_after_one_retry(status):
    fake = FakeShopify()
    fake.script = [httpx2.Response(status), httpx2.Response(status)]
    with pytest.raises(StoreUnavailableError) as excinfo:
        make_client(fake).query(QUERY)
    assert len(fake.requests) == 2 and not isinstance(excinfo.value, StoreAuthenticationError)


def test_a_timeout_becomes_a_safe_error():
    fake = FakeShopify()
    fake.script = [httpx2.ReadTimeout("slow")]
    with pytest.raises(StoreUnavailableError, match="in time"):
        make_client(fake).query(QUERY)


def test_a_network_failure_becomes_a_safe_error():
    fake = FakeShopify()
    fake.script = [httpx2.ConnectError("no route")]
    with pytest.raises(StoreUnavailableError, match="could not be reached"):
        make_client(fake).query(QUERY)


@pytest.mark.parametrize("body", [b"<html>oops</html>", b"[1, 2]", b'"text"', b"", b"null"])
def test_unreadable_answers_are_refused(body):
    fake = FakeShopify()
    fake.script = [httpx2.Response(200, content=body)]
    with pytest.raises(StoreUnavailableError):
        make_client(fake).query(QUERY)


def test_an_oversized_answer_is_refused_while_it_is_being_read(monkeypatch):
    monkeypatch.setattr(settings, "shopify_max_response_bytes", 1000)
    fake = FakeShopify()
    fake.script = [httpx2.Response(200, content=b'{"data": {"x": "' + b"a" * 5000 + b'"}}')]
    with pytest.raises(StoreUnavailableError, match="too large"):
        make_client(fake).query(QUERY)


def test_graphql_errors_without_data_are_an_error():
    fake = FakeShopify()
    fake.script = [graphql(None, errors=[{"message": "Online Store channel is locked.", "extensions": {"code": "BAD_REQUEST"}}], status=400)]
    with pytest.raises(StoreUnavailableError):
        make_client(fake).query(QUERY)


def test_access_denied_errors_mean_the_connection_needs_attention():
    fake = FakeShopify()
    fake.script = [graphql(None, errors=[{"message": "no", "extensions": {"code": "ACCESS_DENIED"}}])]
    with pytest.raises(StoreAuthenticationError):
        make_client(fake).query(QUERY)


def test_partial_data_with_errors_is_still_used(caplog):
    """For example: stock levels denied for one field, but the rest of the product came back."""
    fake = FakeShopify()
    fake.script = [graphql({"node": {"id": "x"}}, errors=[{"message": "m", "extensions": {"code": "ACCESS_DENIED"}}])]
    with caplog.at_level(logging.WARNING):
        assert make_client(fake).query(QUERY) == {"node": {"id": "x"}}
    assert "ACCESS_DENIED" in caplog.text


# --- what is (not) written to the logs ---


def test_logs_never_hold_the_token_shopifys_messages_or_customer_words(caplog):
    secret_words = "very-private-customer-words"
    fake = FakeShopify()
    fake.script = [
        graphql(None, errors=[{"message": f"Invalid search: {secret_words} {TOKEN}", "extensions": {"code": "SEARCH_ERROR"}}], status=400),
        httpx2.Response(401, text=f"unauthorised {TOKEN}"),
        httpx2.Response(500, text=f"boom {secret_words}"),
        httpx2.Response(500, text=f"boom {secret_words}"),
    ]
    client = make_client(fake)
    with caplog.at_level(logging.DEBUG):
        for _ in range(3):
            with pytest.raises(StoreUnavailableError):
                client.query(QUERY, {"query": secret_words})
    assert TOKEN not in caplog.text and secret_words not in caplog.text
    assert "SEARCH_ERROR" in caplog.text  # the error CODE is kept for debugging


def test_error_messages_shown_to_callers_are_fixed_text(caplog):
    fake = FakeShopify()
    fake.script = [httpx2.Response(500, text=f"internal {TOKEN} detail"), httpx2.Response(500, text="x")]
    with pytest.raises(StoreUnavailableError) as excinfo:
        make_client(fake).query(QUERY)
    assert TOKEN not in str(excinfo.value) and "internal" not in str(excinfo.value)
