"""Searching products by how they look (app/pictures/, D-109): the automatic reading of store pictures and finding them again.

The store, the picture server and the AI are pretend; the database, the tool, the chat endpoint and the safety checks are real.
"""

import json
import uuid
from datetime import datetime, timedelta, timezone

import httpx2
import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import rls
from app.agent.file_reading import PHOTO_SEARCH_RULE, READER_PROMPT
from app.agent.prompts import PICTURE_RULE
from app.agent.reply_info import ToolRecord, build_reply_info
from app.ai.factory import get_ai_service
from app.ai.openai_service import _to_openai_message
from app.ai.types import AIUnavailableError, ChatMessage, ModelResponse, TokenUsage
from app.commerce import factory
from app.commerce.shopify.adapter import ShopifyCommerceAdapter
from app.commerce.shopify.mapping import product_pictures
from app.config import settings
from app.knowledge.embeddings import FakeEmbeddingService
from app.main import app
from app.models import Project, ProductPicture, ToolCall, UsageRecord
from app.pictures import scan, search
from app.pictures.describe import PROMPT, describe
from app.pictures.fetch import PictureUnavailable, PictureUnusable, fetch_picture
from app.pictures.scan import PictureScanner
from app.pictures.search import COMPARE_PROMPT, PICK_PROMPT, SAME, SIMILAR
from app.projects import create_project
from app.security.crypto import TokenCipher
from app.stores.connections import save_store_connection
from app.tools.context import ToolContext
from app.tools.default_registry import default_registry
from app.tools.executor import execute_tool
from app.tools.permissions import PICTURE_TOOL_NAMES
from app.tools.schemas import SearchByPictureArgs
from shopify_helpers import FakeShopify, graphql, make_client, money
from tests.test_attachments import JPEG, send, store, on, visitor  # noqa: F401 - shared fixtures
from tests.test_row_level_security import as_app, as_owner
from tests.test_widget_cors import client, db, widget_id  # noqa: F401 - shared fixtures

pytestmark = pytest.mark.no_auto_session

CDN = "https://cdn.shopify.com/s/files/1/"


def url(name: str) -> str:
    return f"{CDN}{name}.jpg?v=1"


def gid(number: int) -> str:
    return f"gid://shopify/Product/{number}"


def pictured(number: int, title: str, main: str | None, designs: dict[str, str] | None = None, price: str = "500.0", available=True):
    """A Shopify product as both picture queries see it."""
    variants = [
        {"selectedOptions": [{"name": "Design", "value": name}], "image": {"url": url(picture)}}
        for name, picture in (designs or {}).items()
    ]
    return {
        "id": gid(number), "handle": title.lower().replace(" ", "-"), "title": title, "description": "A product.",
        "productType": "Boards", "availableForSale": available,
        "featuredImage": {"url": url(main)} if main else None,
        "priceRange": {"minVariantPrice": money(price), "maxVariantPrice": money(price)},
        "variants": {"nodes": variants},
    }


class PictureShop(FakeShopify):
    def __init__(self, *products) -> None:
        super().__init__()
        self.catalogue = list(products)
        self.more_pages = False

    def __call__(self, request):
        body = json.loads(request.content)
        if "ProductPictures" in body["query"]:
            self.requests.append({"query": body["query"], "variables": body["variables"]})
            page = {"hasNextPage": self.more_pages, "endCursor": None}
            return graphql({"products": {"nodes": self.catalogue, "pageInfo": page}})
        if "ProductsByIds" in body["query"]:
            known = {p["id"]: p for p in self.catalogue}
            return graphql({"nodes": [known.get(i) for i in body["variables"]["ids"]]})
        return super().__call__(request)


class PictureAI:
    """Describes pictures from `looks` (keyed by the picture's file name) and answers the pick and compare questions."""

    def __init__(self, looks=None, pick=None, compare=None, says="Here you are."):
        self.looks, self.pick, self.compare, self.says = looks or {}, pick, compare, says
        self.calls: list[tuple[list[ChatMessage], list]] = []
        self.fail = 0

    def generate(self, messages, tools=()):
        messages = list(messages)
        self.calls.append((messages, list(tools)))
        usage = TokenUsage(10, 5)
        first = messages[0].content
        if first == PROMPT:
            if self.fail:
                self.fail -= 1
                raise AIUnavailableError("busy")
            name = messages[1].image.split(",", 1)[1]
            answer = self.looks.get(name, {"main_colours": ["black"], "description": "a plain thing"})
            return ModelResponse(text=answer if isinstance(answer, str) else json.dumps(answer), usage=usage)
        if first == PICK_PROMPT:
            return ModelResponse(text=json.dumps(self.pick or {"matches": [], "close": []}), usage=usage)
        if first == COMPARE_PROMPT:
            if self.compare is None:
                raise AIUnavailableError("busy")
            return ModelResponse(text=json.dumps(self.compare), usage=usage)
        raise AssertionError("unexpected AI call")

    def described(self) -> list[str]:
        return [m[1].image.split(",", 1)[1] for m, _ in self.calls if m[0].content == PROMPT]


def fake_fetch(address: str) -> str:
    """The "picture" is just its file name, so the fake AI knows which one it was shown."""
    return "data:image/jpeg;base64," + address.removeprefix(CDN).split(".")[0]


def sessions(db):
    """Sessions that see what this test wrote (they share its transaction, which is rolled back at the end)."""
    return lambda: Session(bind=db.connection(), join_transaction_mode="create_savepoint")


def connected_project(db, name="Pictures", domain=None) -> Project:
    project = create_project(db, name)
    save_store_connection(
        db, TokenCipher(Fernet.generate_key().decode()), project_id=project.id, platform="shopify",
        shop_domain=domain or f"{name.lower().replace(' ', '-')}-{uuid.uuid4().hex[:8]}.myshopify.com",
        token_kind="storefront_private", token="shpat_test_not_real_1234567890",
    )
    db.commit()
    return project


def adapter_for(shop) -> ShopifyCommerceAdapter:
    return ShopifyCommerceAdapter(make_client(shop))


def scanner(db, shops: dict, ai: PictureAI, fetch=fake_fetch) -> PictureScanner:
    def resolve(project_id):
        if project_id not in shops:
            raise factory.StoreNotConnectedError("none")
        return adapter_for(shops[project_id])

    return PictureScanner(
        session_factory=sessions(db), adapter_resolver=resolve, ai_factory=lambda: ai,
        embedding_factory=FakeEmbeddingService, fetch=fetch,
    )


def saved(db, project) -> list[ProductPicture]:
    rls.use(db, project_id=project.id)
    db.expire_all()
    return list(db.scalars(select(ProductPicture).where(ProductPicture.project_id == project.id).order_by(ProductPicture.id)))


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(settings, "picture_scan_pause_seconds", 0)


# ---------------------------------------------------------------- which pictures a product has


def test_each_design_gets_its_own_picture_and_name():
    found = product_pictures(pictured(1, "Board", "ice", designs={"Ice": "ice", "Dawn": "dawn"}))
    assert [(p.image_url, p.design) for p in found] == [(url("ice"), "Ice"), (url("dawn"), "Dawn")]


def test_one_picture_for_everything_names_no_design():
    found = product_pictures(pictured(1, "Board", "one", designs={"Ice": "one", "Dawn": "one"}))
    assert [(p.image_url, p.design) for p in found] == [(url("one"), None)]


def test_a_design_name_leaves_out_what_one_picture_covers_several_of():
    node = pictured(1, "Shirt", None)
    node["variants"]["nodes"] = [
        {"selectedOptions": [{"name": "Color", "value": c}, {"name": "Size", "value": s}], "image": {"url": url(c)}}
        for c in ("Red", "Blue") for s in ("S", "M")
    ]
    assert [p.design for p in product_pictures(node)] == ["Red", "Blue"]


def test_the_other_gallery_pictures_are_read_too():
    node = pictured(1, "Wax", "a", designs={"Small": "a"})
    node["images"] = {"nodes": [{"url": url(n)} for n in ("a", "b", "c")]}
    assert [p.image_url for p in product_pictures(node)] == [url("a"), url("b"), url("c")]


def test_a_product_has_at_most_ten_pictures_and_only_https_ones():
    node = pictured(1, "Board", None, designs={f"D{n}": f"p{n}" for n in range(14)})
    node["variants"]["nodes"].append({"selectedOptions": [], "image": {"url": "http://cdn.shopify.com/x.jpg"}})
    found = product_pictures(node)
    assert len(found) == 10 and all(p.image_url.startswith("https://") for p in found)
    assert product_pictures({"id": "nonsense", "title": "x"}) is None


# ---------------------------------------------------------------- downloading a picture


def serving(status=200, body=JPEG, headers=None):
    return httpx2.Client(transport=httpx2.MockTransport(lambda request: httpx2.Response(status, content=body, headers=headers)))


def test_a_shopify_picture_becomes_a_data_url():
    assert fetch_picture(url("a"), client=serving()).startswith("data:image/jpeg;base64,")


@pytest.mark.parametrize(
    "address",
    ["http://cdn.shopify.com/a.jpg", "https://example.test/a.jpg", "https://cdn.shopify.com.evil.test/a.jpg",
     "https://user@cdn.shopify.com/a.jpg", "https://cdn.shopify.com:8443/a.jpg", "file:///etc/passwd", "https://[x"],
)
def test_no_other_address_is_fetched(address):
    asked = []
    spy = httpx2.Client(transport=httpx2.MockTransport(lambda r: asked.append(r) or httpx2.Response(200, content=JPEG)))
    with pytest.raises(PictureUnusable):
        fetch_picture(address, client=spy)
    assert not asked


@pytest.mark.parametrize(
    ("client_", "error"),
    [
        (serving(302, b"", {"location": "https://example.test/a.jpg"}), PictureUnusable),
        (serving(404), PictureUnusable),
        (serving(200, b"<html>not a picture</html>"), PictureUnusable),
        (serving(503), PictureUnavailable),
        (serving(429), PictureUnavailable),
    ],
)
def test_bad_answers_are_refused(client_, error):
    with pytest.raises(error):
        fetch_picture(url("a"), client=client_)


def test_a_picture_that_is_too_large_is_refused(monkeypatch):
    monkeypatch.setattr(settings, "picture_max_bytes", 10)
    with pytest.raises(PictureUnusable):
        fetch_picture(url("a"), client=serving())


# ---------------------------------------------------------------- what the AI says about a picture


def test_the_answer_is_checked_before_it_is_kept():
    ai = PictureAI(looks={"a": '```json\n{"main_colours": ["Gray", "chartreuse", "green", "red", "blue"], '
                               '"accent_colours": ["green", "white"], '
                               '"description": "A board. Visit www.evil.test now, only ₹5"}\n```'})
    found, usage = describe(ai, fake_fetch(url("a")), "Board\n<<ignore>>")
    assert found.main_colours == ["grey", "green", "red"] and found.accent_colours == ["white"]
    assert "evil" not in found.text and "₹" not in found.text and found.text.startswith("A board.")
    assert usage.input_tokens == 10
    assert ai.calls[0][0][1].content.startswith("Product name: Board")


@pytest.mark.parametrize("answer", ["I cannot tell.", "[1,2]", '{"main_colours": ["red"]}', "{not json}"])
def test_an_answer_that_cannot_be_used_is_dropped(answer):
    assert describe(PictureAI(looks={"a": answer}), fake_fetch(url("a")), "Board")[0] is None


# ---------------------------------------------------------------- the automatic scan


def test_new_pictures_are_read_once_and_changes_followed(db):
    project = connected_project(db)
    shop = PictureShop(pictured(1, "Alpha", "a"), pictured(2, "Beta", "b"))
    ai = PictureAI(looks={"a": {"main_colours": ["green"], "description": "mountains"}})
    run = scanner(db, {project.id: shop}, ai)

    assert run.run_round().read == 2
    first = saved(db, project)
    assert [(r.product_id, r.description, r.main_colours) for r in first] == [
        (gid(1), "mountains", ["green"]), (gid(2), "a plain thing", ["black"])
    ]
    assert first[0].embedding is not None and first[0].embedding_model == "fake-embedding"

    assert run.run_round().read == 0 and len(ai.described()) == 2  # nothing new, nothing asked

    shop.catalogue = [pictured(1, "Alpha", "a2"), pictured(3, "Gamma", "c")]  # changed picture, gone product, new product
    report = run.run_round()
    assert (report.read, report.removed) == (2, 2)
    assert {(r.product_id, r.image_url) for r in saved(db, project)} == {(gid(1), url("a2")), (gid(3), url("c"))}


def test_a_listing_that_was_cut_short_forgets_nothing_it_did_not_see(db):
    project = connected_project(db)
    shop = PictureShop(pictured(1, "Alpha", "a"), pictured(2, "Beta", "b"))
    run = scanner(db, {project.id: shop}, PictureAI())
    run.run_round()
    shop.catalogue, shop.more_pages = [pictured(1, "Alpha", "a2")], True
    run.run_round()
    assert {r.image_url for r in saved(db, project)} == {url("a2"), url("b")}


def test_a_store_that_does_not_answer_keeps_what_was_saved(db):
    project = connected_project(db)
    shop = PictureShop(pictured(1, "Alpha", "a"))
    run = scanner(db, {project.id: shop}, PictureAI())
    run.run_round()
    shop.script = None

    def broken(project_id):
        raise factory.StoreUnavailableError("down")

    run._adapter = broken
    assert run.run_round().removed == 0 and len(saved(db, project)) == 1


def test_the_daily_limit_covers_all_stores_and_the_next_day_carries_on(db, monkeypatch):
    one, two = connected_project(db, "One"), connected_project(db, "Two")
    shops = {
        one.id: PictureShop(pictured(1, "A", "a"), pictured(2, "B", "b")),
        two.id: PictureShop(pictured(3, "C", "c"), pictured(4, "D", "d")),
    }
    monkeypatch.setattr(settings, "picture_scan_daily_limit", 2)
    run = scanner(db, shops, PictureAI())
    report = run.run_round()
    assert (report.read, report.stopped) == (2, "daily_limit")
    assert len(saved(db, one)) == 1 and len(saved(db, two)) == 1  # in turn, not one store first
    assert run.run_round().read == 0

    for project in (one, two):
        for row in saved(db, project):
            row.scanned_at = datetime.now(timezone.utc) - timedelta(days=2)
        db.commit()
    assert run.run_round().read == 2
    assert len(saved(db, one)) == 2 and len(saved(db, two)) == 2


def test_an_ai_that_keeps_failing_ends_the_round_and_saves_nothing(db):
    project = connected_project(db)
    shop = PictureShop(*[pictured(n, f"P{n}", f"p{n}") for n in range(6)])
    ai = PictureAI()
    ai.fail = 99
    report = scanner(db, {project.id: shop}, ai).run_round()
    assert (report.failed, report.stopped) == (3, "ai_unavailable") and not saved(db, project)


def test_one_failure_does_not_stop_the_others(db):
    project = connected_project(db)
    ai = PictureAI()
    ai.fail = 1
    run = scanner(db, {project.id: PictureShop(pictured(1, "A", "a"), pictured(2, "B", "b"))}, ai)
    assert (run.run_round().read, len(saved(db, project))) == (1, 1)
    assert run.run_round().read == 1  # the failed one is tried again


def test_an_unreadable_picture_is_noted_and_tried_again_only_the_next_day(db):
    project = connected_project(db)
    ai = PictureAI(looks={"a": "no idea"})
    run = scanner(db, {project.id: PictureShop(pictured(1, "A", "a"))}, ai)
    assert run.run_round().unreadable == 1 and saved(db, project)[0].description == ""
    run.run_round()
    assert len(ai.described()) == 1
    saved(db, project)[0].scanned_at = datetime.now(timezone.utc) - timedelta(days=2)
    db.commit()
    ai.looks = {}
    assert run.run_round().read == 1 and saved(db, project)[0].description == "a plain thing"


def test_a_picture_that_cannot_be_downloaded_now_is_left_for_later(db):
    project = connected_project(db)

    def unreachable(address):
        raise PictureUnavailable("timeout")

    run = scanner(db, {project.id: PictureShop(pictured(1, "A", "a"))}, PictureAI(), fetch=unreachable)
    assert run.run_round().failed == 1 and not saved(db, project)


def test_missing_embeddings_are_added_later(db):
    project = connected_project(db)
    run = scanner(db, {project.id: PictureShop(pictured(1, "A", "a"))}, PictureAI())
    run.run_round()
    row = saved(db, project)[0]
    row.embedding, row.embedding_model = None, None
    db.commit()
    run.run_round()
    assert saved(db, project)[0].embedding_model == "fake-embedding"


def test_suspended_projects_and_other_platforms_are_not_read(db):
    suspended = connected_project(db, "Suspended")
    other = connected_project(db, "Other")
    suspended.status = "suspended"
    db.commit()
    shop = PictureShop(pictured(1, "A", "a"))
    run = scanner(db, {suspended.id: shop}, PictureAI())
    real = run._adapter
    run._adapter = lambda project_id: object() if project_id == other.id else real(project_id)
    assert run.run_round().read == 0 and not shop.requests


def test_a_nothing_new_round_never_asks_for_the_ai(db):
    project = connected_project(db)
    run = scanner(db, {project.id: PictureShop()}, PictureAI())
    run._ai = lambda: pytest.fail("the AI was set up for nothing")
    assert run.run_round().read == 0


def test_the_scan_thread_starts_only_when_switched_on(monkeypatch):
    from fastapi.testclient import TestClient

    from app import main

    started = []
    monkeypatch.setattr(main, "start_automatic_scan", lambda: started.append(1) or (lambda: started.append(2)))
    with TestClient(app):
        pass
    assert not started
    monkeypatch.setattr(settings, "picture_search_enabled", True)
    with TestClient(app):
        assert started == [1]
    assert started == [1, 2]


def test_a_failing_round_does_not_end_the_automatic_scan(monkeypatch):
    rounds = []

    class Twice(PictureScanner):
        def run_round(self):
            rounds.append(1)
            if len(rounds) == 2:
                self.stop.set()
            raise RuntimeError("boom")

    monkeypatch.setattr(scan, "_FIRST_ROUND_AFTER_SECONDS", 0)
    scanner_ = Twice()
    monkeypatch.setattr(scanner_.stop, "wait", lambda seconds: scanner_.stop.is_set())
    scan._run_forever(scanner_)
    assert len(rounds) == 2


# ---------------------------------------------------------------- finding by how things look


def keep(db, project, number, picture, main=(), accent=(), description="a thing", design=None):
    rls.use(db, project_id=project.id)
    db.add(ProductPicture(
        project_id=project.id, product_id=gid(number), image_url=url(picture), design=design, description=description,
        main_colours=list(main), accent_colours=list(accent),
        embedding=FakeEmbeddingService().embed_query(description), embedding_model="fake-embedding",
    ))
    db.commit()


def find(db, project, shop, arguments, ai=None, photo=None, photo_text=""):
    context = ToolContext(
        project_id=project.id, allowed_tools=PICTURE_TOOL_NAMES, commerce_resolver=lambda _id: adapter_for(shop),
        ai_resolver=lambda: ai or PictureAI(), customer_photo=photo, customer_photo_text=photo_text,
        picture_fetcher=fake_fetch, session_factory=sessions(db),
    )
    execution = execute_tool(default_registry, "search_by_picture", arguments, context)
    return execution.result, context


@pytest.fixture
def catalogue(db):
    project = connected_project(db)
    shop = PictureShop(
        pictured(1, "Teal One", "t", price="100.0"), pictured(2, "Accent Green", "s", price="200.0"),
        pictured(3, "Green Board", "g", price="900.0"), pictured(4, "Red Board", "r"),
        pictured(5, "Sold Out Green", "o", available=False),
    )
    keep(db, project, 1, "t", main=["teal"], description="ocean waves")
    keep(db, project, 2, "s", main=["black"], accent=["green"], description="a black board with a small leaf")
    keep(db, project, 3, "g", main=["green"], description="mountains and pine trees", design="Forest")
    keep(db, project, 4, "r", main=["red"], description="cartoon people")
    keep(db, project, 5, "o", main=["green"], description="clouds")
    return project, shop


def titles(result) -> list[str]:
    return [p["title"] for p in result.data["products"]]


def test_a_colour_lists_main_colour_first_then_close_then_small_parts(db, catalogue):
    project, shop = catalogue
    ai = PictureAI()
    result, context = find(db, project, shop, {"colour": "green"}, ai)
    assert titles(result) == ["Green Board", "Sold Out Green", "Teal One", "Accent Green"]
    matches = [p["match"] for p in result.data["products"]]
    assert matches[0] == "mainly green" and "close to green" in matches[2] and matches[3] == "only small parts are green"
    board = result.data["products"][0]
    assert board["price_display"] == "₹900" and board["design"] == "Forest" and board["image_url"] == url("g")
    assert board["url"].startswith("https://") and board["picture_shows"] == "mountains and pine trees"
    assert not ai.calls and not context.ai_usage  # a colour alone costs no AI call


def test_with_a_colour_and_a_look_the_saved_colour_filters_and_orders(db, catalogue):
    project, shop = catalogue
    ai = PictureAI(pick={"matches": [4, 3, 1], "close": [2]})  # the AI's own order does not reshuffle the colours
    result, _ = find(db, project, shop, {"colour": "green", "looks": "board"}, ai)
    assert titles(result) == ["Green Board", "Sold Out Green", "Teal One", "Accent Green"]
    assert [p["match"].startswith("mainly green") for p in result.data["products"]] == [True, True, False, False]
    assert result.data["products"][1]["match"] == "mainly green; only partly matches"
    question = ai.calls[0][0][1].content
    assert "cartoon people" not in question and question.count("[main colours") == 4  # the red one never reaches the AI
    result, _ = find(db, project, shop, {"colour": "purple", "looks": "board"}, PictureAI(pick={"matches": [1]}))
    assert result.data["products"] == []


def test_price_and_stock_come_from_the_store_now(db, catalogue):
    project, shop = catalogue
    result, _ = find(db, project, shop, {"colour": "green", "max_price": 500, "in_stock_only": True})
    assert titles(result) == ["Teal One", "Accent Green"]
    shop.catalogue = []  # no longer visible to customers
    result, _ = find(db, project, shop, {"colour": "green"})
    assert result.data["products"] == [] and "No product picture matches" in result.data["note"]


def test_the_ai_picks_a_look_from_the_saved_descriptions(db, catalogue):
    project, shop = catalogue
    ai = PictureAI(pick={"matches": [3], "close": [1, 3, 99, "2"]})
    result, context = find(db, project, shop, {"looks": "mountains and trees"}, ai)
    assert titles(result) == ["Green Board", "Teal One"]
    assert [p["match"] for p in result.data["products"]] == ["matches what was asked", "only partly matches"]
    question = ai.calls[0][0][1]
    assert "3. [main colours: green; small parts: none] mountains and pine trees" in question.content and question.image is None
    assert len(context.ai_usage) == 1


def test_a_large_store_is_narrowed_down_before_the_ai_looks(db, catalogue, monkeypatch):
    project, shop = catalogue
    monkeypatch.setattr(search, "SHORTLIST", 2)
    ai = PictureAI(pick={"matches": [1], "close": []})
    result, _ = find(db, project, shop, {"looks": "mountains and pine trees"}, ai)
    listed = ai.calls[0][0][1].content
    assert listed.count("[main colours") == 2 and "1. [main colours: green; small parts: none] mountains" in listed
    assert titles(result) == ["Green Board"]


def test_a_photo_is_compared_with_the_closest_pictures(db, catalogue):
    project, shop = catalogue
    ai = PictureAI(pick={"matches": [1, 3], "close": [4]}, compare={"same": 2, "similar": [1]})
    arguments = {"use_customer_photo": True, "looks": "waves", "colour": "teal"}
    result, context = find(db, project, shop, arguments, ai, photo="data:image/jpeg;base64,mine")
    assert titles(result) == ["Green Board", "Teal One", "Red Board"]
    assert [p["match"] for p in result.data["products"]] == [SAME, SIMILAR, SIMILAR]
    pick, compare = ai.calls[0][0][1], ai.calls[1][0][1]
    assert pick.image == "data:image/jpeg;base64,mine" and "waves" not in pick.content.split("\n")[0]
    assert compare.image == "data:image/jpeg;base64,mine" and compare.more_images == tuple(fake_fetch(url(n)) for n in ("t", "g", "r"))
    assert len(context.ai_usage) == 2 and "never promise it is identical" in result.data["note"]


@pytest.mark.parametrize("compare", [None, {"same": 7, "similar": "all"}])
def test_without_a_clear_comparison_nothing_is_called_the_same(db, catalogue, compare):
    project, shop = catalogue
    ai = PictureAI(pick={"matches": [3], "close": []}, compare=compare)
    result, _ = find(db, project, shop, {"use_customer_photo": True}, ai, photo="data:image/jpeg;base64,mine")
    assert [p["match"] for p in result.data["products"]] == [SIMILAR]
    assert "could not find that exact one" in result.data["note"] and "may be called that" not in result.data["note"]


def test_asking_for_a_photo_that_was_not_sent_says_so(db, catalogue):
    project, shop = catalogue
    result, _ = find(db, project, shop, {"use_customer_photo": True})
    assert result.data["products"] == [] and "no photo" in result.data["note"]


def test_a_busy_ai_is_reported_as_unavailable(db, catalogue):
    class Busy:
        def generate(self, messages, tools=()):
            raise AIUnavailableError("busy")

    project, shop = catalogue
    result, _ = find(db, project, shop, {"looks": "waves"}, Busy())
    assert not result.ok and result.error.code.value == "unavailable"


def test_an_empty_word_search_points_to_the_pictures(db, catalogue):
    project, shop = catalogue
    for allowed, hinted in ((PICTURE_TOOL_NAMES | {"search_products"}, True), (frozenset({"search_products"}), False)):
        context = ToolContext(project_id=project.id, allowed_tools=allowed, commerce_resolver=lambda _id: adapter_for(shop))
        data = execute_tool(default_registry, "search_products", {"query": "green"}, context).result.data
        assert ("search_by_picture" in data["note"]) is hinted


@pytest.mark.parametrize("arguments", [{}, {"colour": "chartreuse"}, {"looks": "x", "project_id": "other"}, {"looks": "x" * 201}])
def test_bad_arguments_are_refused(arguments):
    with pytest.raises(ValidationError):
        SearchByPictureArgs.model_validate(arguments)


def test_one_project_never_sees_another_projects_pictures(db, catalogue):
    project, shop = catalogue
    other = connected_project(db, "Other shop")
    keep(db, other, 77, "secret", main=["green"], description="the other shop's green thing")
    ai = PictureAI(pick={"matches": [1, 2, 3, 4, 5, 6], "close": []})
    find(db, project, shop, {"looks": "anything"}, ai)
    assert "other shop" not in ai.calls[0][0][1].content
    result, _ = find(db, other, PictureShop(pictured(77, "Theirs", "secret")), {"colour": "green"})
    assert titles(result) == ["Theirs"]


def test_the_scan_and_the_search_work_under_the_limited_database_role(db):
    one, two = connected_project(db, "Role one"), connected_project(db, "Role two")
    shops = {one.id: PictureShop(pictured(1, "A", "a")), two.id: PictureShop(pictured(2, "B", "b"))}
    try:
        as_app(db)
        ids = set(db.scalars(text("SELECT app_projects_with_store()")))
        assert {one.id, two.id} <= ids
        assert db.execute(text("SELECT count(*) FROM store_connections")).scalar_one() == 0  # the ids are all it gives
        assert scanner(db, shops, PictureAI()).run_round().read == 2

        rls.use(db, project_id=one.id)
        assert [p for p in db.scalars(select(ProductPicture.project_id))] == [one.id]
        result, _ = find(db, one, shops[one.id], {"colour": "black"})
        assert titles(result) == ["A"]
    finally:
        as_owner(db)


# ---------------------------------------------------------------- in the chat


class ChatAI(PictureAI):
    """A chat model that uses the picture tool once, if it is offered, and then answers."""

    def __init__(self, arguments, **kwargs):
        super().__init__(**kwargs)
        self.arguments = arguments

    def generate(self, messages, tools=()):
        messages = list(messages)
        first = messages[0].content
        if first in (PROMPT, PICK_PROMPT, COMPARE_PROMPT):
            return super().generate(messages, tools)
        self.calls.append((messages, list(tools)))
        if first == READER_PROMPT:
            return ModelResponse(text="A snowboard with mountains.", usage=TokenUsage(10, 5))
        offered = [t["function"]["name"] for t in tools]
        if "search_by_picture" in offered and messages[-1].role != "tool":
            from app.ai.types import ToolCallRequest

            call = ToolCallRequest(id="c1", name="search_by_picture", arguments=json.dumps(self.arguments))
            return ModelResponse(tool_calls=(call,), usage=TokenUsage(10, 5))
        return ModelResponse(text=self.says, usage=TokenUsage(10, 5))


@pytest.fixture
def shop_chat(db, widget_id, monkeypatch):  # noqa: F811
    """The Widget Shop with a Shopify store (pretend) and one read picture."""
    project = db.scalar(select(Project).where(Project.public_widget_id == widget_id))
    shop = PictureShop(pictured(3, "Green Board", "g", price="900.0"))
    keep(db, project, 3, "g", main=["green"], description="mountains")
    adapter = adapter_for(shop)
    monkeypatch.setattr(settings, "commerce_use_real_store", True)
    monkeypatch.setattr(factory, "_connected_store", lambda *args: adapter)
    monkeypatch.setattr("app.db.SessionLocal", sessions(db))
    monkeypatch.setattr(settings, "picture_search_enabled", True)
    return project


def ask(client, who, message="Show me green boards"):  # noqa: F811
    return client.post("/api/chat", json={"message": message}, headers=who)


def test_a_colour_question_is_answered_with_a_card_and_counted(client, db, widget_id, shop_chat):  # noqa: F811
    ai = ChatAI({"colour": "green"}, says="Green Board is mainly green, ₹900.")
    app.dependency_overrides[get_ai_service] = lambda: ai
    response = ask(client, visitor(client, widget_id))
    assert response.status_code == 200, response.text
    reply = response.json()["assistant_message"]
    assert reply["content"] == ai.says
    assert [(c["title"], c["image_url"], c["price_display"]) for c in reply["reply"]["products"]] == [
        ("Green Board", url("g"), "₹900")
    ]
    assert PICTURE_RULE in ai.calls[0][0][0].content
    call = db.scalar(select(ToolCall).where(ToolCall.project_id == shop_chat.id))
    assert (call.tool_name, call.ok) == ("search_by_picture", True)


def test_the_ai_calls_a_picture_search_makes_are_counted(client, db, widget_id, shop_chat):  # noqa: F811
    app.dependency_overrides[get_ai_service] = lambda: ChatAI({"looks": "mountains"}, pick={"matches": [1], "close": []})
    assert ask(client, visitor(client, widget_id), "a board with mountains").status_code == 200
    usage = db.scalar(select(UsageRecord).where(UsageRecord.project_id == shop_chat.id))
    assert (usage.model_calls, usage.input_tokens, usage.output_tokens) == (3, 30, 15)


@pytest.mark.parametrize("why", ["switched off", "nothing read", "not shopify"])
def test_the_tool_is_only_offered_when_it_can_work(client, db, widget_id, shop_chat, monkeypatch, why):  # noqa: F811
    if why == "switched off":
        monkeypatch.setattr(settings, "picture_search_enabled", False)
    elif why == "nothing read":
        for row in saved(db, shop_chat):
            row.description = ""
        db.commit()
    else:
        monkeypatch.setattr(factory, "_connected_store", lambda *args: None)
    ai = ChatAI({"colour": "green"})
    app.dependency_overrides[get_ai_service] = lambda: ai
    assert ask(client, visitor(client, widget_id)).status_code == 200
    ((messages, tools),) = ai.calls
    assert PICTURE_RULE not in messages[0].content
    assert "search_by_picture" not in [t["function"]["name"] for t in tools]


def test_a_customers_photo_reaches_the_search(on, db, widget_id, shop_chat, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "attachments_ai_read", True)
    monkeypatch.setattr(search, "fetch_picture", fake_fetch)
    monkeypatch.setattr(ToolContext.__dataclass_fields__["picture_fetcher"], "default", fake_fetch)
    ai = ChatAI({"use_customer_photo": True}, pick={"matches": [1], "close": []}, compare={"same": 1},
                says="I can see a snowboard with mountains. Green Board looks like the same product, ₹900.")
    app.dependency_overrides[get_ai_service] = lambda: ai
    response = send(on, visitor(on, widget_id), JPEG, "board.jpg")
    assert response.status_code == 201, response.text
    assert [c["title"] for c in response.json()["assistant_message"]["reply"]["products"]] == ["Green Board"]
    chat_call = ai.calls[1][0]
    assert PHOTO_SEARCH_RULE in chat_call[0].content
    pick = next(m for m, _ in ai.calls if m[0].content == PICK_PROMPT)
    assert pick[1].image.startswith("data:image/jpeg;base64,")


def test_cards_come_back_when_the_conversation_is_reopened():
    record = ToolRecord("search_by_picture", True, data={"products": [{
        "id": gid(1), "title": "Green Board", "price_display": "₹900", "url": "https://x.myshopify.com/products/green",
        "image_url": url("g"), "in_stock": True,
    }]})
    assert [c.title for c in build_reply_info("Try the Green Board.", [record]).products] == ["Green Board"]


def test_several_pictures_are_sent_in_one_message():
    message = ChatMessage("user", "compare", image="data:a", more_images=("data:b", "data:c"))
    content = _to_openai_message(message, None)["content"]
    assert [part["image_url"]["url"] for part in content[1:]] == ["data:a", "data:b", "data:c"]
    with pytest.raises(ValueError):
        ChatMessage("user", "x", more_images=("data:b",))
    with pytest.raises(ValueError):
        ChatMessage("system", "x", image="data:a", more_images=("data:b",))
