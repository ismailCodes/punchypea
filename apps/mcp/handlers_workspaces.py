"""MCP tools and shared builders for Workspace Discovery & Cross-Workspace Orchestration."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from apps.api.schemas import AccountSummary
from apps.api.scoping import WorkspaceScope
from apps.boards.models import Board
from apps.boards.serializers import serialize_board_summary
from apps.calendar.models import CustomCalendarEvent
from apps.composer.models import Idea, PlatformPost
from apps.inbox.models import InboxMessage
from apps.mcp.context import (
    WORKSPACE_TARGET_PROPERTIES,
    get_scopes,
    resolve_candidates,
    resolve_scope,
    serialize_media,
    serialize_post,
    visible_media_qs_for_scopes,
    visible_posts_qs_for_scopes,
    wrap_text,
)
from apps.mcp.protocol import INVALID_PARAMS, JsonRpcError
from apps.mcp.tools import Tool, register_tool

_PENDING_APPROVAL_STATES = ("pending_review", "pending_client", "changes_requested", "on_hold")


def build_workspace_summary(scope: WorkspaceScope, api_key: Any, *, include_counts: bool = True) -> dict[str, Any]:
    """Serialize one accessible WorkspaceScope with live permissions and safe counts."""
    ws = scope.workspace
    data: dict[str, Any] = {
        "id": str(ws.id),
        "name": ws.name,
        "slug": scope.slug,
        "organization_id": str(ws.organization_id),
        "organization_name": ws.organization.name,
        "role": scope.role_name,
        "is_default": scope.is_default,
        "timezone": ws.effective_timezone,
        "approval_workflow_mode": ws.approval_workflow_mode,
        "account_scope": getattr(api_key, "account_scope", "allowlist"),
        "accounts_count": len(scope.allowlisted_accounts),
        "allowlisted_account_ids": [str(sa.id) for sa in scope.allowlisted_accounts],
        "accounts": [
            AccountSummary.from_social_account(sa).model_dump(mode="json") for sa in scope.allowlisted_accounts
        ],
        "effective_permissions": scope.effective_permissions,
    }
    if include_counts:
        visible_posts = visible_posts_qs_for_scopes(api_key, [scope])
        unread_inbox = 0
        if scope.allowlisted_account_ids and scope.effective_permissions.get("use_inbox", False):
            unread_inbox = InboxMessage.objects.filter(
                workspace_id=ws.id,
                social_account_id__in=list(scope.allowlisted_account_ids),
                status=InboxMessage.Status.UNREAD,
            ).count()
        data["counts"] = {
            "boards": Board.objects.filter(workspace_id=ws.id, is_archived=False, parent_board__isnull=True).count(),
            "ideas": Idea.objects.filter(workspace_id=ws.id).count(),
            "drafts": visible_posts.filter(
                Exists(PlatformPost.objects.filter(post_id=OuterRef("pk"), status="draft"))
            ).count(),
            "scheduled": visible_posts.filter(
                Exists(PlatformPost.objects.filter(post_id=OuterRef("pk"), status="scheduled"))
            ).count(),
            "pending_approvals": visible_posts.filter(
                Exists(
                    PlatformPost.objects.filter(
                        post_id=OuterRef("pk"),
                        status__in=("pending_review", "pending_client"),
                    )
                )
            ).count(),
            "unread_inbox": unread_inbox,
        }
    return data


def build_workspace_overview_data(scope: WorkspaceScope, api_key: Any) -> dict[str, Any]:
    """Return a rich overview payload for one WorkspaceScope."""
    ws = scope.workspace
    now = timezone.now()
    horizon = now + timedelta(days=14)

    summary = build_workspace_summary(scope, api_key, include_counts=True)
    recent_boards = [
        serialize_board_summary(b)
        for b in Board.objects.filter(workspace_id=ws.id, is_archived=False, parent_board__isnull=True).order_by(
            "-updated_at"
        )[:10]
    ]
    recent_ideas = [
        {
            "id": str(i.id),
            "title": i.title,
            "group": i.group.name if i.group else None,
            "tags": i.tags or [],
            "post_id": str(i.post_id) if i.post_id else None,
            "updated_at": i.updated_at.isoformat(),
        }
        for i in Idea.objects.select_related("group").filter(workspace_id=ws.id).order_by("-updated_at")[:10]
    ]
    upcoming_posts = [
        serialize_post(p, scope)
        for p in visible_posts_qs_for_scopes(api_key, [scope])
        .prefetch_related("platform_posts__social_account")
        .filter(scheduled_at__isnull=False, scheduled_at__gte=now, scheduled_at__lte=horizon)
        .order_by("scheduled_at")[:10]
    ]
    events = [
        {
            "id": str(ev.id),
            "title": ev.title,
            "description": ev.description,
            "start_date": ev.start_date.isoformat(),
            "end_date": ev.end_date.isoformat(),
            "color": ev.color,
        }
        for ev in CustomCalendarEvent.objects.filter(
            workspace_id=ws.id,
            end_date__gte=now.date(),
            start_date__lte=horizon.date(),
        ).order_by("start_date")[:10]
    ]
    return {
        "workspace": summary,
        "recent_boards": recent_boards,
        "recent_ideas": recent_ideas,
        "upcoming_posts": upcoming_posts,
        "upcoming_events": events,
    }


def build_cross_workspace_agenda_data(
    scopes: list[WorkspaceScope],
    api_key: Any,
    *,
    days: int = 14,
    include_drafts: bool = True,
    include_events: bool = True,
) -> dict[str, Any]:
    """Compile upcoming scheduled posts, proposed drafts, events, and pending approvals."""
    now = timezone.now()
    until = now + timedelta(days=days)
    scope_by_ws = {s.workspace.id: s for s in scopes}
    ws_ids = list(scope_by_ws.keys())

    visible_posts = visible_posts_qs_for_scopes(api_key, scopes).prefetch_related("platform_posts__social_account")
    scheduled_qs = visible_posts.filter(
        scheduled_at__isnull=False,
        scheduled_at__gte=now,
        scheduled_at__lte=until,
    ).order_by("scheduled_at")[:100]

    scheduled_items = []
    for p in scheduled_qs:
        s = scope_by_ws[p.workspace_id]
        scheduled_items.append(
            {
                "workspace_id": str(p.workspace_id),
                "workspace_name": s.workspace.name,
                "workspace_slug": s.slug,
                "post": serialize_post(p, s),
            }
        )

    draft_items: list[dict[str, Any]] = []
    if include_drafts:
        draft_qs = (
            visible_posts.filter(
                Exists(PlatformPost.objects.filter(post_id=OuterRef("pk"), status="draft")),
            )
            .filter(
                Q(proposed_publish_at__isnull=True) | Q(proposed_publish_at__gte=now, proposed_publish_at__lte=until)
            )
            .order_by("proposed_publish_at", "-updated_at")[:50]
        )
        for p in draft_qs:
            s = scope_by_ws[p.workspace_id]
            draft_items.append(
                {
                    "workspace_id": str(p.workspace_id),
                    "workspace_name": s.workspace.name,
                    "workspace_slug": s.slug,
                    "post": serialize_post(p, s),
                }
            )

    events: list[dict[str, Any]] = []
    if include_events and ws_ids:
        ev_qs = CustomCalendarEvent.objects.filter(
            workspace_id__in=ws_ids,
            end_date__gte=now.date(),
            start_date__lte=until.date(),
        ).order_by("start_date")[:100]
        for ev in ev_qs:
            s = scope_by_ws[ev.workspace_id]
            events.append(
                {
                    "id": str(ev.id),
                    "workspace_id": str(ev.workspace_id),
                    "workspace_name": s.workspace.name,
                    "title": ev.title,
                    "description": ev.description,
                    "start_date": ev.start_date.isoformat(),
                    "end_date": ev.end_date.isoformat(),
                    "color": ev.color,
                }
            )

    pending_approvals = []
    pending_qs = visible_posts.filter(
        Exists(PlatformPost.objects.filter(post_id=OuterRef("pk"), status__in=_PENDING_APPROVAL_STATES))
    ).order_by("-updated_at")[:50]
    for p in pending_qs:
        s = scope_by_ws[p.workspace_id]
        pending_approvals.append(
            {
                "workspace_id": str(p.workspace_id),
                "workspace_name": s.workspace.name,
                "post": serialize_post(p, s),
            }
        )

    return {
        "window_start": now.isoformat(),
        "window_end": until.isoformat(),
        "days": days,
        "workspace_count": len(scopes),
        "scheduled_posts": scheduled_items,
        "drafts": draft_items,
        "calendar_events": events,
        "pending_approvals": pending_approvals,
    }


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


def _list_workspaces(args: dict, context: dict[str, Any]) -> dict:
    include_counts = bool(args.get("include_counts", True))
    scopes = get_scopes(context)
    api_key = context["api_key"]
    return wrap_text(
        {
            "workspaces": [build_workspace_summary(s, api_key, include_counts=include_counts) for s in scopes],
            "total": len(scopes),
            "scope_mode": getattr(api_key, "scope_mode", "all_workspaces"),
        }
    )


register_tool(
    Tool(
        name="list_workspaces",
        category="workspaces",
        title="List Accessible Workspaces",
        description=(
            "List every workspace accessible to this API key or OAuth connection, including workspaces "
            "with 0 social accounts. Returns workspace id, slug, role, effective_permissions, allowlisted "
            "social accounts, and content counts. Call this first when working across workspaces."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "include_counts": {
                    "type": "boolean",
                    "default": True,
                    "description": "Include board, idea, draft, scheduled, approval, and inbox counts.",
                },
            },
            "additionalProperties": False,
        },
        handler=_list_workspaces,
        read_only=True,
        idempotent=True,
        example_prompt="Show all workspaces I have access to with their permissions and pipeline counts.",
    )
)


def _get_workspace_overview(args: dict, context: dict[str, Any]) -> dict:
    scope = resolve_scope(args, context, require_explicit_if_multi=True)
    return wrap_text(build_workspace_overview_data(scope, context["api_key"]))


register_tool(
    Tool(
        name="get_workspace_overview",
        category="workspaces",
        title="Get Workspace Overview",
        description=(
            "Retrieve a comprehensive executive snapshot for one workspace: settings, effective "
            "permissions, recent Visual Canvas boards, recent ideas, upcoming scheduled posts, and "
            "calendar events. Works seamlessly even when the workspace has 0 social accounts."
        ),
        input_schema={
            "type": "object",
            "properties": {**WORKSPACE_TARGET_PROPERTIES},
            "additionalProperties": False,
        },
        handler=_get_workspace_overview,
        read_only=True,
        idempotent=True,
        example_prompt="Give me an executive overview of the Client Launch workspace.",
    )
)


def _get_cross_workspace_agenda(args: dict, context: dict[str, Any]) -> dict:
    days_raw = args.get("days", 14)
    if isinstance(days_raw, bool) or not isinstance(days_raw, int) or days_raw < 1 or days_raw > 90:
        raise JsonRpcError(INVALID_PARAMS, "days must be an integer between 1 and 90")
    scopes = resolve_candidates(args, context)
    payload = build_cross_workspace_agenda_data(
        scopes,
        context["api_key"],
        days=days_raw,
        include_drafts=bool(args.get("include_drafts", True)),
        include_events=bool(args.get("include_events", True)),
    )
    return wrap_text(payload)


register_tool(
    Tool(
        name="get_cross_workspace_agenda",
        category="workspaces",
        title="Get Cross-Workspace Agenda",
        description=(
            "Aggregate upcoming scheduled posts, drafts, custom calendar events, and pending approvals "
            "across all accessible workspaces (or filter to one via workspace_id / workspace_slug)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "days": {"type": "integer", "minimum": 1, "maximum": 90, "default": 14},
                "include_drafts": {"type": "boolean", "default": True},
                "include_events": {"type": "boolean", "default": True},
            },
            "additionalProperties": False,
        },
        handler=_get_cross_workspace_agenda,
        read_only=True,
        idempotent=True,
        example_prompt="Build my 14-day cross-workspace production agenda and highlight pending approvals.",
    )
)


_SEARCH_TYPES = ("boards", "ideas", "posts", "media")


def _search_workspace_content(args: dict, context: dict[str, Any]) -> dict:
    query = str(args.get("query") or "").strip()
    if not query:
        raise JsonRpcError(INVALID_PARAMS, "query is required and cannot be empty")
    raw_types = args.get("types")
    if raw_types is None:
        wanted_types = set(_SEARCH_TYPES)
    elif isinstance(raw_types, list) and all(t in _SEARCH_TYPES for t in raw_types):
        wanted_types = set(raw_types)
    else:
        raise JsonRpcError(INVALID_PARAMS, f"types must be a subset of {list(_SEARCH_TYPES)}")

    limit_raw = args.get("limit", 15)
    if isinstance(limit_raw, bool) or not isinstance(limit_raw, int) or limit_raw < 1 or limit_raw > 50:
        raise JsonRpcError(INVALID_PARAMS, "limit must be an integer between 1 and 50")

    scopes = resolve_candidates(args, context)
    scope_by_ws = {s.workspace.id: s for s in scopes}
    ws_ids = list(scope_by_ws.keys())
    results: dict[str, Any] = {"query": query}

    if "boards" in wanted_types:
        boards = (
            Board.objects.filter(workspace_id__in=ws_ids, is_archived=False)
            .filter(Q(title__icontains=query) | Q(description__icontains=query))
            .order_by("-updated_at")[:limit_raw]
        )
        results["boards"] = [
            {
                **serialize_board_summary(b),
                "workspace_name": scope_by_ws[b.workspace_id].workspace.name,
            }
            for b in boards
        ]

    if "ideas" in wanted_types:
        ideas = (
            Idea.objects.select_related("group")
            .filter(workspace_id__in=ws_ids)
            .filter(Q(title__icontains=query) | Q(description__icontains=query))
            .order_by("-updated_at")[:limit_raw]
        )
        results["ideas"] = [
            {
                "id": str(i.id),
                "workspace_id": str(i.workspace_id),
                "workspace_name": scope_by_ws[i.workspace_id].workspace.name,
                "title": i.title,
                "group": i.group.name if i.group else None,
                "tags": i.tags or [],
                "post_id": str(i.post_id) if i.post_id else None,
            }
            for i in ideas
        ]

    if "posts" in wanted_types:
        posts = (
            visible_posts_qs_for_scopes(context["api_key"], scopes)
            .prefetch_related("platform_posts__social_account")
            .filter(Q(title__icontains=query) | Q(caption__icontains=query))
            .order_by("-updated_at")[:limit_raw]
        )
        results["posts"] = [serialize_post(p, scope_by_ws[p.workspace_id]) for p in posts]

    if "media" in wanted_types:
        from apps.media_library.models import MediaAsset

        media_qs = MediaAsset.objects.with_last_used_at(visible_media_qs_for_scopes(scopes)).filter(
            processing_status="completed"
        )
        media_qs = MediaAsset.objects.search(query, queryset=media_qs).order_by("-created_at")[:limit_raw]
        results["media"] = [serialize_media(m) for m in media_qs]

    return wrap_text(results)


register_tool(
    Tool(
        name="search_workspace_content",
        category="workspaces",
        title="Search Across Workspaces",
        description=(
            "Search Visual Canvas boards, Ideas, allowlisted Posts, and Media assets across all "
            "accessible workspaces (or narrow to one workspace via workspace_id / workspace_slug)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "query": {"type": "string", "minLength": 1, "maxLength": 200},
                "types": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(_SEARCH_TYPES)},
                    "description": "Defaults to searching boards, ideas, posts, and media.",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 15},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        handler=_search_workspace_content,
        read_only=True,
        idempotent=True,
        example_prompt="Search all my workspaces for 'product launch' boards, ideas, and posts.",
    )
)
