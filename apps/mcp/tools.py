"""MCP tool registry with MCP 2025-03-26 tool annotations and catalog metadata.

Each ``Tool`` bundles the protocol metadata a client needs to discover
and invoke the tool (name, description, JSON-schema'd input, annotations)
with the server-side handler.

Tools are registered at import time from ``apps.mcp.handlers`` (and its
domain submodules); the app's ``ready()`` hook forces that import so the
catalog is always complete by the time the transport starts serving.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict
    handler: Callable[[dict, Any], dict]
    # Read-only calls are counted but get no audit-log row (see
    # ``apps.api.middleware._keeps_audit_row``). Defaults to False so a new
    # tool keeps its audit trail until someone decides it doesn't need one.
    read_only: bool = False
    category: str = "general"
    title: str = ""
    destructive: bool = False
    idempotent: bool = False
    open_world: bool = False
    required_permissions: tuple[str, ...] = ()
    example_prompt: str = ""

    def to_mcp_dict(self) -> dict:
        """Wire shape returned by ``tools/list`` per the MCP 2025-03-26 spec."""
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
            "annotations": {
                "title": self.title or self.name.replace("_", " ").title(),
                "readOnlyHint": self.read_only,
                "destructiveHint": self.destructive,
                "idempotentHint": self.idempotent,
                "openWorldHint": self.open_world,
            },
        }


_REGISTRY: dict[str, Tool] = {}


def register_tool(tool: Tool) -> None:
    if tool.name in _REGISTRY:
        raise ValueError(f"Duplicate MCP tool registered: {tool.name}")
    _REGISTRY[tool.name] = tool


def all_tools() -> list[Tool]:
    """Sorted catalog — sort is stable so ``tools/list`` is deterministic."""
    return sorted(_REGISTRY.values(), key=lambda t: t.name)


def get_tool(name: str) -> Tool | None:
    return _REGISTRY.get(name)


def is_read_only_tool(name: str) -> bool:
    tool = _REGISTRY.get(name)
    return tool is not None and tool.read_only


def _reset_registry_for_tests() -> None:  # pragma: no cover
    """Test-only helper for re-importing handlers without collisions."""
    _REGISTRY.clear()
