"""Checks that a project's connected Shopify store really works, using read-only queries.

Run from the backend folder (after connecting the store with scripts.connect_store):

    uv run python -m scripts.check_store
    uv run python -m scripts.check_store --query shoes

It prints the shop details, a few products, one product's details, and whether stock levels
are readable. It never prints the token. If something fails it prints Shopify's own error
text, which is safe here because only invented test searches are sent; that text is never
logged or shown to customers by the app itself.
"""

import argparse
import sys
import uuid

from app import rls
from app.commerce.adapter import CommerceAdapter, CommerceError
from app.commerce.models import SearchCriteria
from app.commerce.shopify.adapter import ShopifyCommerceAdapter
from app.commerce.shopify.client import ShopifyStorefrontClient
from app.config import settings
from app.db import SessionLocal
from app.models import DEFAULT_PROJECT_ID
from app.security.crypto import SecretsError, get_token_cipher
from app.stores.connections import load_store_credentials

_SHOP_QUERY = "query { shop { name primaryDomain { url } paymentSettings { currencyCode } } }"


def run_checks(client: ShopifyStorefrontClient, adapter: CommerceAdapter, query: str | None) -> bool:
    """Run the checks, printing what happens. Returns True if everything worked."""
    ok = True

    print("\n1) The shop")
    try:
        shop = client.query(_SHOP_QUERY)["shop"]
        print(f"   name:      {shop.get('name')}")
        print(f"   address:   {(shop.get('primaryDomain') or {}).get('url')}")
        print(f"   currency:  {(shop.get('paymentSettings') or {}).get('currencyCode')}")
    except CommerceError as error:
        ok = False
        print(f"   FAILED: {type(error).__name__}: {error}")
        for message in client.last_error_messages:
            print(f"   Shopify said: {message}")
        print("   Hint: check that the Headless storefront exists, its token is the PRIVATE one, and the API version is valid.")
        return ok

    print("\n2) Products visible to customers" + (f" matching {query!r}" if query else " (cheapest first)"))
    first_id = None
    try:
        result = adapter.search_products(SearchCriteria(query=query, limit=5))
        if not result.products:
            ok = False
            print("   PROBLEM: no products are visible.")
            print("   Hint: make the products Active and available on the Headless sales channel, and enable the")
            print("   product permissions under Storefront API permissions in the Headless channel.")
        for product in result.products:
            stock = "in stock" if product.in_stock else "SOLD OUT"
            print(f"   - {product.title}  {product.price_display}  [{stock}]  {product.id}")
        print(f"   exact match: {result.exact_match}")
        first_id = result.products[0].id if result.products else None
    except CommerceError as error:
        ok = False
        print(f"   FAILED: {type(error).__name__}: {error}")
        for message in client.last_error_messages:
            print(f"   Shopify said: {message}")

    if first_id:
        print("\n3) Details of the first product")
        try:
            product = adapter.get_product(first_id)
            if product is None:
                ok = False
                print("   PROBLEM: the product shown in search could not be fetched by id.")
            else:
                print(f"   {product.title}: {len(product.variants)} variant(s), options {product.available_options}")
                print(f"   price: {product.price_display}   in stock: {product.in_stock}")
                low = [v.title for v in product.variants if v.low_stock]
                print(f"   low-stock variants: {low or 'none'}")
                readable = getattr(adapter, "_inventory_allowed", True)
                print(f"   stock levels readable: {'yes' if readable else 'NO (enable inventory under Storefront API permissions)'}")
        except CommerceError as error:
            ok = False
            print(f"   FAILED: {type(error).__name__}: {error}")
            for message in client.last_error_messages:
                print(f"   Shopify said: {message}")
    return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a project's Shopify connection.")
    parser.add_argument("--query", help="a test search word, for example shoes")
    parser.add_argument("--project-id", type=uuid.UUID, default=DEFAULT_PROJECT_ID)
    args = parser.parse_args(argv)

    try:
        cipher = get_token_cipher()
    except SecretsError as error:
        print(f"Cannot start: {error}")
        return 2
    with SessionLocal() as db:
        rls.use(db, project_id=args.project_id)
        try:
            credentials = load_store_credentials(db, cipher, project_id=args.project_id)
        except SecretsError as error:
            print(f"Cannot open the stored connection: {error}")
            return 2
    if credentials is None:
        print("This project has no active store connection. Connect it first:")
        print("  uv run python -m scripts.connect_store --domain your-store.myshopify.com")
        return 2

    print(f"Shop: {credentials.shop_domain}   API version: {settings.shopify_api_version}   token: set (not shown)")
    client = ShopifyStorefrontClient(credentials)
    adapter = ShopifyCommerceAdapter(client, expose_quantities=settings.expose_exact_stock)
    ok = run_checks(client, adapter, args.query)
    print("\nRESULT:", "everything worked" if ok else "something needs attention (see above)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
