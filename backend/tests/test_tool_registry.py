"""Phase 3, Step B: the registry, tool definitions, permissions, and size words."""

import json
import uuid

import pytest

from app.models import DEFAULT_PROJECT_ID
from app.tools.base import Tool
from app.tools.default_registry import build_default_registry, default_registry
from app.tools.normalize import normalize_size
from app.tools.permissions import ALL_TOOL_NAMES, CART_TOOL_NAMES, ORDER_TOOL_NAMES, PICTURE_TOOL_NAMES, get_allowed_tools
from app.tools.registry import ToolRegistry
from app.tools.schemas import SearchKnowledgeArgs


def test_default_registry_has_the_expected_tools():
    # The four first tools, plus compare_products (plan task 3.14).
    assert default_registry.names == {
        "search_products",
        "get_product_details",
        "compare_products",
        "check_inventory",
        "search_knowledge",
        "request_human_help",  # Phase 9: asks the store's team to follow up; writes our own data only
        "lookup_order",  # Phase 9: offered only to projects that opted in (D-085)
        "check_return_eligibility",  # Phase 9: read-only, needs an order proved in this chat
        "request_return",  # Phase 9: only PROPOSES; the customer's button confirms
        "get_cart",  # Phase 9: offered only when the store platform can hold carts
        "change_cart",
        "search_by_picture",  # D-109: offered only when a Shopify store's pictures have been read
    }
    assert default_registry.names == ALL_TOOL_NAMES | ORDER_TOOL_NAMES | CART_TOOL_NAMES | PICTURE_TOOL_NAMES


def test_registering_the_same_name_twice_is_an_error():
    registry = ToolRegistry()
    tool = Tool("x", "does x", SearchKnowledgeArgs, lambda args, ctx: {})
    registry.register(tool)
    with pytest.raises(ValueError):
        registry.register(tool)


def test_definitions_use_openai_function_format():
    definitions = default_registry.definitions(ALL_TOOL_NAMES)
    assert len(definitions) == len(ALL_TOOL_NAMES) == 6
    for definition in definitions:
        assert definition["type"] == "function"
        function = definition["function"]
        assert function["name"] and len(function["description"]) > 40
        assert function["parameters"]["type"] == "object"
        assert function["parameters"]["additionalProperties"] is False


def test_definitions_show_only_allowed_tools():
    definitions = default_registry.definitions({"search_products", "not_a_real_tool"})
    assert [d["function"]["name"] for d in definitions] == ["search_products"]
    assert default_registry.definitions(set()) == []


def test_definitions_never_mention_a_project():
    text = json.dumps(default_registry.definitions(ALL_TOOL_NAMES)).lower()
    assert "project" not in text


def test_definitions_have_no_noisy_title_fields():
    for definition in default_registry.definitions(ALL_TOOL_NAMES):
        assert '"title"' not in json.dumps(definition)


def test_definitions_are_a_reasonable_size_for_every_request():
    """They are sent with every AI call, so they cost money each time."""
    assert len(json.dumps(default_registry.definitions(ALL_TOOL_NAMES))) < 6000


def test_building_the_registry_twice_gives_independent_registries():
    assert build_default_registry() is not default_registry
    assert build_default_registry().names == default_registry.names


# --- permissions ---


def test_default_project_may_use_all_tools():
    assert get_allowed_tools(DEFAULT_PROJECT_ID) == ALL_TOOL_NAMES


def test_unknown_project_may_use_no_tools():
    """Fail closed: a project that has not been set up gets nothing."""
    assert get_allowed_tools(uuid.uuid4()) == frozenset()


# --- everyday size words ---


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("medium", "M"),
        ("Medium size", "M"),
        ("  LARGE ", "L"),
        ("small", "S"),
        ("extra large", "XL"),
        ("Extra-Large", "XL"),
        ("xl", "XL"),
        ("xxl", "XXL"),
        ("M", "M"),
        ("9", "9"),
        ("UK 9", "UK 9"),  # unknown words pass through untouched
        ("free size", "free size"),
    ],
)
def test_normalize_size(said, expected):
    assert normalize_size(said) == expected


def test_normalize_size_keeps_none():
    assert normalize_size(None) is None
