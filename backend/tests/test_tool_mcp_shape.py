"""Decision D-065: tools are called directly today, and every tool stays MCP-shaped.

An MCP tool is a name, a description and an `inputSchema` (a JSON Schema object). Our tools already
have exactly those three things. These tests keep it that way, so an MCP layer can be added later
without redesigning the tools, and they keep `docs/ARCHITECTURE.md` honest about which tools use
direct calling.
"""

import json
import re
from pathlib import Path

import pytest

from app.tools.default_registry import default_registry
from app.tools.permissions import get_allowed_tools
from app.models import DEFAULT_PROJECT_ID

# MCP tool names: 1 to 128 characters of letters, digits, underscore, hyphen and dot.
MCP_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
# Fields the AI must never be able to set: scope and credentials come from the backend only.
FORBIDDEN_ARGUMENT_NAMES = {"project", "project_id", "platform", "tenant", "tenant_id", "token", "api_key", "password", "secret"}
ARCHITECTURE = Path(__file__).resolve().parents[2] / "docs" / "ARCHITECTURE.md"


def mcp_tools() -> list[dict]:
    """Our tool definitions, written the way an MCP server would list them."""
    names = default_registry.names
    return [
        {
            "name": d["function"]["name"],
            "description": d["function"]["description"],
            "inputSchema": d["function"]["parameters"],
        }
        for d in default_registry.definitions(names)
    ]


def refs_in(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref":
                yield value
            else:
                yield from refs_in(value)
    elif isinstance(node, list):
        for item in node:
            yield from refs_in(item)


def test_there_are_tools_to_check():
    assert {t["name"] for t in mcp_tools()} >= {"search_products", "get_product_details", "check_inventory", "search_knowledge"}


@pytest.mark.parametrize("tool", mcp_tools(), ids=lambda t: t["name"])
class TestEveryToolIsMcpShaped:
    def test_the_name_is_a_valid_mcp_name(self, tool):
        assert MCP_NAME.fullmatch(tool["name"])

    def test_the_description_tells_the_ai_what_the_tool_is_for(self, tool):
        assert len(tool["description"].strip()) >= 40

    def test_the_input_schema_is_a_json_schema_object(self, tool):
        schema = tool["inputSchema"]
        assert schema["type"] == "object"
        assert isinstance(schema.get("properties", {}), dict)
        assert set(schema.get("required", [])) <= set(schema.get("properties", {}))

    def test_unknown_fields_are_refused(self, tool):
        assert tool["inputSchema"].get("additionalProperties") is False

    def test_the_ai_cannot_set_the_project_platform_or_credentials(self, tool):
        assert not FORBIDDEN_ARGUMENT_NAMES & set(tool["inputSchema"].get("properties", {}))

    def test_every_reference_in_the_schema_resolves(self, tool):
        schema = tool["inputSchema"]
        defs = schema.get("$defs", {})
        for ref in refs_in(schema):
            assert ref.startswith("#/$defs/") and ref.removeprefix("#/$defs/") in defs, ref

    def test_the_definition_survives_json_exactly(self, tool):
        assert json.loads(json.dumps(tool)) == tool


def test_tool_names_are_unique_and_every_project_tool_exists():
    names = [t["name"] for t in mcp_tools()]
    assert len(names) == len(set(names))
    assert set(get_allowed_tools(DEFAULT_PROJECT_ID)) <= set(names)


def test_the_architecture_document_lists_every_tool_as_direct_calling():
    """V2 requires documenting which tools use direct calling and which use MCP."""
    text = ARCHITECTURE.read_text(encoding="utf-8")
    assert "### Tool interface" in text
    section = text.split("### Tool interface", 1)[1].split("\n### ", 1)[0]
    rows = {line.split("|")[1].strip(" `"): line for line in section.splitlines() if line.startswith("| `")}
    for name in default_registry.names:
        assert name in rows, f"ARCHITECTURE.md does not list the tool {name}"
        transport = rows[name].split("|")[2].strip()
        assert transport in {"direct tool calling", "MCP"}, f"{name}: say 'direct tool calling' or 'MCP', not {transport!r}"
    if all(row.split("|")[2].strip() == "direct tool calling" for row in rows.values()):
        assert "No tool uses MCP today" in section, "every tool is direct, so the section must say that no tool uses MCP"
