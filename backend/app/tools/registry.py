"""The list of tools that exist, and how they are described to the AI."""

from collections.abc import Iterable
from typing import Any

from app.tools.base import Tool


def _strip_titles(node: Any) -> Any:
    """Remove the auto-generated 'title' fields from a JSON schema. They only add noise
    (and tokens) for the AI."""
    if isinstance(node, dict):
        return {k: _strip_titles(v) for k, v in node.items() if k != "title"}
    if isinstance(node, list):
        return [_strip_titles(item) for item in node]
    return node


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Tool already registered: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    @property
    def names(self) -> frozenset[str]:
        return frozenset(self._tools)

    def definitions(self, allowed: Iterable[str]) -> list[dict[str, Any]]:
        """Tool definitions to show the AI, in OpenAI's function-calling format.

        Only tools in `allowed` are included, so the AI never even learns about tools its
        project may not use.
        """
        allowed_set = set(allowed)
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": _strip_titles(tool.args_model.model_json_schema()),
                },
            }
            for name, tool in sorted(self._tools.items())
            if name in allowed_set
        ]
