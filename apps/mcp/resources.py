"""MCP Resources & Resource Templates (`resources/list`, `resources/templates/list`, `resources/read`).

All resource reads enforce live ``WorkspaceMembership`` RBAC + ``ApiKey`` scope
and channel allowlists via ``apps.mcp.context`` and reuse the same builders as
MCP tools so schema, redaction, and tenant boundaries never drift.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from typing import Any

from django.utils import timezone

from apps.boards.models import Board
from apps.boards.providers import list_providers
from apps.boards.serializers import serialize_board_state
from apps.composer.models import Idea
from apps.mcp.context import (
    activate_scope,
    get_scopes,
    parse_uuid,
    render_board_markdown,
    wrap_text,
)
from apps.mcp.handlers_ops import build_intelligence_status_data, build_workspace_calendar_data
from apps.mcp.handlers_workspaces import (
    build_cross_workspace_agenda_data,
    build_workspace_overview_data,
    build_workspace_summary,
)
from apps.mcp.protocol import INVALID_PARAMS, JsonRpcError

RESOURCE_TEMPLATES: tuple[dict[str, str], ...] = (
    {
        "uriTemplate": "punchypea://workspaces/{workspace_id}/overview",
        "name": "Workspace Overview Snapshot",
        "description": "Permissions, accounts, recent boards, ideas, and upcoming posts for a workspace.",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "punchypea://workspaces/{workspace_id}/boards/{board_id}",
        "name": "Visual Canvas Board (JSON)",
        "description": "Full 2D Visual Canvas board graph (items, columns, SVG connectors, sub-boards).",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "punchypea://workspaces/{workspace_id}/boards/{board_id}/markdown",
        "name": "Visual Canvas Board (Markdown)",
        "description": "AI-friendly structured Markdown digest of a Visual Canvas board, columns, and shot specs.",
        "mimeType": "text/markdown",
    },
    {
        "uriTemplate": "punchypea://workspaces/{workspace_id}/calendar",
        "name": "Workspace 14-Day Calendar",
        "description": "Upcoming scheduled posts, draft proposals, and custom calendar milestones.",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "punchypea://workspaces/{workspace_id}/ideas",
        "name": "Workspace Ideas Backlog",
        "description": "Kanban Idea cards and groups inside the workspace.",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "punchypea://workspaces/{workspace_id}/intelligence",
        "name": "Organization Intelligence Status",
        "description": "Subscription readiness, plan, and supported analysis operations.",
        "mimeType": "application/json",
    },
)

STATIC_RESOURCES: tuple[dict[str, str], ...] = (
    {
        "uri": "punchypea://workspaces",
        "name": "Accessible Workspaces Directory",
        "description": "Live directory of every accessible workspace, effective permissions, accounts, and counts.",
        "mimeType": "application/json",
    },
    {
        "uri": "punchypea://agenda/cross-workspace",
        "name": "14-Day Cross-Workspace Agenda",
        "description": "Unified schedule, proposed drafts, custom calendar events, and pending approvals across workspaces.",
        "mimeType": "application/json",
    },
    {
        "uri": "punchypea://shot-providers",
        "name": "Shot Inspiration Providers",
        "description": "Configured cinematography reference providers and filter options.",
        "mimeType": "application/json",
    },
)

_WS_OVERVIEW_RE = re.compile(r"^punchypea://workspaces/([0-9a-fA-F-]{36})/overview$")
_WS_CALENDAR_RE = re.compile(r"^punchypea://workspaces/([0-9a-fA-F-]{36})/calendar$")
_WS_IDEAS_RE = re.compile(r"^punchypea://workspaces/([0-9a-fA-F-]{36})/ideas$")
_WS_INTEL_RE = re.compile(r"^punchypea://workspaces/([0-9a-fA-F-]{36})/intelligence$")
_WS_BOARD_JSON_RE = re.compile(r"^punchypea://workspaces/([0-9a-fA-F-]{36})/boards/([0-9a-fA-F-]{36})$")
_WS_BOARD_MD_RE = re.compile(r"^punchypea://workspaces/([0-9a-fA-F-]{36})/boards/([0-9a-fA-F-]{36})/markdown$")


def list_resources_for_context(context: dict[str, Any]) -> dict[str, Any]:
    """Build dynamic bounded ``resources/list`` entries scoped to the caller."""
    resources: list[dict[str, str]] = [dict(r) for r in STATIC_RESOURCES]
    scopes = get_scopes(context)[:5]
    if scopes:
        ws_ids = [s.workspace.id for s in scopes]
        scope_by_ws = {s.workspace.id: s for s in scopes}
        for s in scopes:
            resources.append(
                {
                    "uri": f"punchypea://workspaces/{s.workspace.id}/overview",
                    "name": f"{s.workspace.name} — Overview",
                    "description": f"Live overview, permissions, and counts for {s.workspace.name}.",
                    "mimeType": "application/json",
                }
            )
            resources.append(
                {
                    "uri": f"punchypea://workspaces/{s.workspace.id}/calendar",
                    "name": f"{s.workspace.name} — 14-Day Calendar",
                    "description": f"Upcoming scheduled posts and milestones in {s.workspace.name}.",
                    "mimeType": "application/json",
                }
            )
        recent_boards = Board.objects.filter(
            workspace_id__in=ws_ids,
            is_archived=False,
            parent_board__isnull=True,
        ).order_by("-updated_at")[:10]
        for b in recent_boards:
            ws_name = scope_by_ws[b.workspace_id].workspace.name
            resources.append(
                {
                    "uri": f"punchypea://workspaces/{b.workspace_id}/boards/{b.id}/markdown",
                    "name": f"Canvas Brief: {b.title} ({ws_name})",
                    "description": "Structured Markdown digest of this Visual Canvas board.",
                    "mimeType": "text/markdown",
                }
            )
    return {"resources": resources}


def list_resource_templates() -> dict[str, Any]:
    return {"resourceTemplates": [dict(t) for t in RESOURCE_TEMPLATES]}


def _json_contents(uri: str, payload: Any) -> dict[str, Any]:
    return {
        "contents": [
            {
                "uri": uri,
                "mimeType": "application/json",
                "text": json.dumps(payload, default=str, indent=2),
            }
        ]
    }


def _text_contents(uri: str, text: str, mime_type: str = "text/markdown") -> dict[str, Any]:
    return {"contents": [{"uri": uri, "mimeType": mime_type, "text": text}]}


def _resolve_scope_by_id(context: dict[str, Any], raw_ws_id: str):
    ws_uuid = parse_uuid(raw_ws_id, "workspace_id")
    scopes = get_scopes(context)
    scope = next((s for s in scopes if s.workspace.id == ws_uuid), None)
    if scope is None:
        raise JsonRpcError(INVALID_PARAMS, "Resource not found")
    activate_scope(context, scope)
    return scope


def read_resource_for_context(uri: Any, context: dict[str, Any]) -> dict[str, Any]:
    """Read and tenant-validate one ``punchypea://`` resource URI."""
    if not isinstance(uri, str) or not uri.strip():
        raise JsonRpcError(INVALID_PARAMS, "uri is required")
    uri = uri.strip()
    api_key = context["api_key"]
    scopes = get_scopes(context)

    if uri == "punchypea://workspaces":
        return _json_contents(
            uri,
            {
                "workspaces": [build_workspace_summary(s, api_key, include_counts=True) for s in scopes],
                "total": len(scopes),
            },
        )

    if uri == "punchypea://agenda/cross-workspace":
        return _json_contents(uri, build_cross_workspace_agenda_data(scopes, api_key, days=14))

    if uri == "punchypea://shot-providers":
        return _json_contents(uri, {"providers": list_providers()})

    if match := _WS_OVERVIEW_RE.match(uri):
        scope = _resolve_scope_by_id(context, match.group(1))
        return _json_contents(uri, build_workspace_overview_data(scope, api_key))

    if match := _WS_CALENDAR_RE.match(uri):
        scope = _resolve_scope_by_id(context, match.group(1))
        today = timezone.now().date()
        return _json_contents(
            uri,
            build_workspace_calendar_data(
                [scope],
                api_key,
                start_date=today,
                end_date=today + timedelta(days=14),
            ),
        )

    if match := _WS_IDEAS_RE.match(uri):
        scope = _resolve_scope_by_id(context, match.group(1))
        ideas = (
            Idea.objects.select_related("group")
            .filter(workspace=scope.workspace)
            .order_by("group__position", "position", "-updated_at")[:100]
        )
        return _json_contents(
            uri,
            {
                "workspace_id": str(scope.workspace.id),
                "workspace_name": scope.workspace.name,
                "ideas": [
                    {
                        "id": str(i.id),
                        "title": i.title,
                        "description": i.description,
                        "tags": i.tags or [],
                        "group": i.group.name if i.group else None,
                        "post_id": str(i.post_id) if i.post_id else None,
                        "updated_at": i.updated_at.isoformat(),
                    }
                    for i in ideas
                ],
            },
        )

    if match := _WS_INTEL_RE.match(uri):
        scope = _resolve_scope_by_id(context, match.group(1))
        return _json_contents(uri, build_intelligence_status_data(scope, context))

    if match := (_WS_BOARD_JSON_RE.match(uri) or _WS_BOARD_MD_RE.match(uri)):
        is_markdown = uri.endswith("/markdown")
        scope = _resolve_scope_by_id(context, match.group(1))
        board_uuid = parse_uuid(match.group(2), "board_id")
        board = (
            Board.objects.select_related("workspace", "parent_board", "idea")
            .filter(id=board_uuid, workspace=scope.workspace, is_archived=False)
            .first()
        )
        if board is None:
            raise JsonRpcError(INVALID_PARAMS, "Resource not found")
        if is_markdown:
            return _text_contents(uri, render_board_markdown(board), mime_type="text/markdown")
        return _json_contents(uri, serialize_board_state(board))

    raise JsonRpcError(INVALID_PARAMS, f"Unknown resource URI: {uri}")


def explorer_resource_catalog() -> dict[str, Any]:
    """Return static + template definitions for the MCP & AI Studio Web UI Explorer."""
    return {
        "static": [dict(r) for r in STATIC_RESOURCES],
        "templates": [dict(t) for t in RESOURCE_TEMPLATES],
    }


__all__ = [
    "RESOURCE_TEMPLATES",
    "STATIC_RESOURCES",
    "explorer_resource_catalog",
    "list_resource_templates",
    "list_resources_for_context",
    "read_resource_for_context",
    "wrap_text",
]
