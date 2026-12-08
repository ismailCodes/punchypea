"""MCP tools for Calendar, Queues, Approvals, Comments, and Intelligence."""

from __future__ import annotations

import time
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from ninja.errors import HttpError

from apps.api.limits import check_platform_quota
from apps.api.pagination import encode_offset_cursor
from apps.api.scoping import WorkspaceScope
from apps.approvals.comments import create_comment
from apps.approvals.services import (
    approve_post,
    reject_post,
    request_changes,
    request_hold,
    resume_hold,
    submit_for_review,
)
from apps.calendar.models import CustomCalendarEvent, Queue
from apps.calendar.services import QueueFullError, add_to_queue
from apps.common.validators import is_valid_hex_color
from apps.composer.models import PlatformPost
from apps.composer.services import transition_platform_post
from apps.intelligence.models import IntelligenceSubscription, IntelligenceUsageEvent
from apps.intelligence.services.client import IntelligenceAPIClient
from apps.intelligence.services.exceptions import IntelligenceClientError
from apps.mcp.context import (
    WORKSPACE_TARGET_PROPERTIES,
    activate_scope,
    actor_user,
    get_post_for_context,
    get_scopes,
    parse_iso_date,
    parse_pagination,
    parse_uuid,
    precheck_perm,
    require_perm,
    resolve_list_scopes,
    resolve_scope,
    serialize_post,
    visible_posts_qs_for_scopes,
    wrap_text,
)
from apps.mcp.protocol import INVALID_PARAMS, JsonRpcError
from apps.mcp.tools import Tool, register_tool
from apps.members.models import OrgMembership, has_org_permission

_APPROVAL_STATES = ("pending_review", "pending_client", "changes_requested", "on_hold")
_APPROVAL_LIMIT_DEFAULT = 25
_APPROVAL_LIMIT_MAX = 100


# ---------------------------------------------------------------------------
# Calendar & Queues
# ---------------------------------------------------------------------------


def build_workspace_calendar_data(
    scopes: list[WorkspaceScope],
    api_key: Any,
    *,
    start_date,
    end_date,
    include_drafts: bool = True,
) -> dict[str, Any]:
    scope_by_ws = {s.workspace.id: s for s in scopes}
    ws_ids = list(scope_by_ws.keys())

    visible = visible_posts_qs_for_scopes(api_key, scopes).prefetch_related("platform_posts__social_account")
    post_filter = Q(scheduled_at__date__gte=start_date, scheduled_at__date__lte=end_date)
    if include_drafts:
        post_filter |= Q(proposed_publish_at__date__gte=start_date, proposed_publish_at__date__lte=end_date)
    posts = visible.filter(post_filter).order_by("scheduled_at", "proposed_publish_at", "id")[:100]

    events = CustomCalendarEvent.objects.filter(
        workspace_id__in=ws_ids,
        end_date__gte=start_date,
        start_date__lte=end_date,
    ).order_by("start_date", "title")[:100]

    return {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "posts": [
            {
                "workspace_id": str(p.workspace_id),
                "workspace_name": scope_by_ws[p.workspace_id].workspace.name,
                "post": serialize_post(p, scope_by_ws[p.workspace_id]),
            }
            for p in posts
        ],
        "events": [
            {
                "id": str(ev.id),
                "workspace_id": str(ev.workspace_id),
                "workspace_name": scope_by_ws[ev.workspace_id].workspace.name,
                "title": ev.title,
                "description": ev.description,
                "start_date": ev.start_date.isoformat(),
                "end_date": ev.end_date.isoformat(),
                "color": ev.color,
            }
            for ev in events
        ],
    }


def _get_calendar_agenda(args: dict, context: dict[str, Any]) -> dict:
    today = timezone.now().date()
    start_date = parse_iso_date(args["start_date"], "start_date") if args.get("start_date") else today
    end_date = (
        parse_iso_date(args["end_date"], "end_date") if args.get("end_date") else (start_date + timedelta(days=14))
    )
    if end_date < start_date:
        raise JsonRpcError(INVALID_PARAMS, "end_date cannot be before start_date")
    if (end_date - start_date).days > 90:
        raise JsonRpcError(INVALID_PARAMS, "Calendar window cannot exceed 90 days")

    scopes = resolve_list_scopes(args, context)
    return wrap_text(
        build_workspace_calendar_data(
            scopes,
            context["api_key"],
            start_date=start_date,
            end_date=end_date,
            include_drafts=bool(args.get("include_drafts", True)),
        )
    )


register_tool(
    Tool(
        name="get_calendar_agenda",
        category="calendar",
        title="Get Calendar Agenda",
        description=(
            "List scheduled posts, draft suggestions (proposed_publish_at), and custom calendar events "
            "over a date window (up to 90 days). Works across workspaces or scoped to one workspace."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "start_date": {"type": "string", "description": "YYYY-MM-DD start date (defaults to today)."},
                "end_date": {"type": "string", "description": "YYYY-MM-DD end date (defaults to start + 14d)."},
                "include_drafts": {"type": "boolean", "default": True},
            },
            "additionalProperties": False,
        },
        handler=_get_calendar_agenda,
        read_only=True,
        idempotent=True,
    )
)


def _create_calendar_event(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    title = str(args.get("title") or "").strip()
    if not title:
        raise JsonRpcError(INVALID_PARAMS, "title is required")
    if "start_date" not in args:
        raise JsonRpcError(INVALID_PARAMS, "start_date is required (YYYY-MM-DD)")
    start_date = parse_iso_date(args["start_date"], "start_date")
    end_date = parse_iso_date(args["end_date"], "end_date") if args.get("end_date") else start_date
    if end_date < start_date:
        raise JsonRpcError(INVALID_PARAMS, "end_date cannot be before start_date")

    color = str(args.get("color") or "#3B82F6").strip()
    if color and not is_valid_hex_color(color):
        raise JsonRpcError(INVALID_PARAMS, "color must be a 6-digit hex color like #3B82F6")

    scope = resolve_scope(args, context, require_explicit_if_multi=True)
    require_perm(context, "create_posts", scope=scope)
    ev = CustomCalendarEvent.objects.create(
        workspace=scope.workspace,
        title=title[:200],
        description=str(args.get("description") or ""),
        start_date=start_date,
        end_date=end_date,
        color=color or "#3B82F6",
        created_by=actor_user(context),
    )
    return wrap_text(
        {
            "id": str(ev.id),
            "workspace_id": str(ev.workspace_id),
            "title": ev.title,
            "description": ev.description,
            "start_date": ev.start_date.isoformat(),
            "end_date": ev.end_date.isoformat(),
            "color": ev.color,
        }
    )


register_tool(
    Tool(
        name="create_calendar_event",
        category="calendar",
        title="Create Calendar Milestone",
        description=(
            "Add a custom milestone or launch event bar on a workspace content calendar. "
            "Works even on 0-account workspaces. Requires create_posts."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "title": {"type": "string", "minLength": 1, "maxLength": 200},
                "start_date": {"type": "string", "description": "YYYY-MM-DD"},
                "end_date": {"type": "string", "description": "YYYY-MM-DD (defaults to start_date)."},
                "description": {"type": "string", "maxLength": 2000, "default": ""},
                "color": {"type": "string", "default": "#3B82F6"},
            },
            "required": ["title", "start_date"],
            "additionalProperties": False,
        },
        handler=_create_calendar_event,
        required_permissions=("create_posts",),
    )
)


def _list_queues(args: dict, context: dict[str, Any]) -> dict:
    scopes = resolve_list_scopes(args, context)
    allowed_ids = [sa_id for s in scopes for sa_id in s.allowlisted_account_ids]
    if not allowed_ids:
        return wrap_text({"queues": []})
    scope_by_ws = {s.workspace.id: s for s in scopes}
    queues = (
        Queue.objects.select_related("social_account", "workspace")
        .prefetch_related("social_account__posting_slots")
        .filter(workspace_id__in=list(scope_by_ws.keys()), social_account_id__in=allowed_ids, is_active=True)
        .order_by("workspace__name", "name")
    )
    items = []
    for q in queues:
        slots = [
            {"day": slot.day_name, "day_of_week": slot.day_of_week, "time": slot.time.strftime("%H:%M")}
            for slot in q.social_account.posting_slots.all()
            if slot.is_active
        ]
        items.append(
            {
                "id": str(q.id),
                "workspace_id": str(q.workspace_id),
                "workspace_name": q.workspace.name,
                "name": q.name,
                "social_account_id": str(q.social_account_id),
                "platform": q.social_account.platform,
                "account_name": q.social_account.account_name,
                "entries_count": q.entries.count(),
                "active_slots": slots,
            }
        )
    return wrap_text({"queues": items})


register_tool(
    Tool(
        name="list_queues",
        category="calendar",
        title="List Publishing Queues",
        description="List active publishing queues and recurring PostingSlots for allowlisted social accounts.",
        input_schema={
            "type": "object",
            "properties": {**WORKSPACE_TARGET_PROPERTIES},
            "additionalProperties": False,
        },
        handler=_list_queues,
        read_only=True,
        idempotent=True,
    )
)


def _enqueue_post(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    precheck_perm(args, context, "publish_directly")
    if "post_id" not in args or "queue_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "post_id and queue_id are required")

    post, scope = get_post_for_context(args, context, args["post_id"])
    require_perm(context, "create_posts", scope=scope)
    require_perm(context, "publish_directly", scope=scope)

    queue_id = parse_uuid(args["queue_id"], "queue_id")
    queue = (
        Queue.objects.select_related("social_account")
        .filter(id=queue_id, workspace=scope.workspace, is_active=True)
        .first()
    )
    if queue is None or queue.social_account_id not in scope.allowlisted_account_ids:
        raise JsonRpcError(INVALID_PARAMS, "Queue not found or not accessible to this credential")

    pp = post.platform_posts.filter(social_account=queue.social_account).first()
    if pp is None:
        raise JsonRpcError(INVALID_PARAMS, "Post does not target this queue's social account")

    try:
        check_platform_quota(queue.social_account)
    except HttpError as exc:
        raise JsonRpcError(
            INVALID_PARAMS,
            f"Per-platform daily quota reached for {queue.social_account.platform}: {exc.message}",
        ) from exc

    priority = bool(args.get("priority", False))
    try:
        with transaction.atomic():
            entry = add_to_queue(post, queue, priority=priority)
            if entry is None:
                raise JsonRpcError(INVALID_PARAMS, "Could not place post in queue")
            pp.refresh_from_db()
            if pp.status == "draft":
                transition_platform_post(pp, "scheduled", scheduled_at=entry.assigned_slot_datetime)
    except (QueueFullError, ValueError) as exc:
        raise JsonRpcError(INVALID_PARAMS, str(exc)) from exc

    post.refresh_from_db()
    return wrap_text(
        {
            "queue_id": str(queue.id),
            "assigned_slot": entry.assigned_slot_datetime.isoformat() if entry.assigned_slot_datetime else None,
            "post": serialize_post(post, scope),
        }
    )


register_tool(
    Tool(
        name="enqueue_post",
        category="calendar",
        title="Enqueue Post in Next Slot",
        description=(
            "Place an existing post into a publishing queue's next available recurring PostingSlot "
            "(or bump to top with priority=true). Requires create_posts and publish_directly."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "post_id": {"type": "string", "format": "uuid"},
                "queue_id": {"type": "string", "format": "uuid"},
                "priority": {"type": "boolean", "default": False},
            },
            "required": ["post_id", "queue_id"],
            "additionalProperties": False,
        },
        handler=_enqueue_post,
        open_world=True,
        required_permissions=("create_posts", "publish_directly"),
    )
)


# ---------------------------------------------------------------------------
# Approvals & Comments
# ---------------------------------------------------------------------------


def _list_approval_queue(args: dict, context: dict[str, Any]) -> dict:
    scopes = resolve_list_scopes(args, context)
    scope_by_ws = {s.workspace.id: s for s in scopes}
    limit, offset = parse_pagination(args, default_limit=_APPROVAL_LIMIT_DEFAULT, max_limit=_APPROVAL_LIMIT_MAX)

    status = args.get("status")
    if status is not None and status not in _APPROVAL_STATES:
        raise JsonRpcError(INVALID_PARAMS, f"status must be one of {list(_APPROVAL_STATES)}")
    target_states = (status,) if status else _APPROVAL_STATES

    qs = (
        visible_posts_qs_for_scopes(context["api_key"], scopes)
        .prefetch_related("platform_posts__social_account", "approval_actions__user")
        .filter(Exists(PlatformPost.objects.filter(post_id=OuterRef("pk"), status__in=target_states)))
        .order_by("-updated_at", "id")
    )

    rows = list(qs[offset : offset + limit + 1])
    has_more = len(rows) > limit
    rows = rows[:limit]
    items = []
    for post in rows:
        scope = scope_by_ws[post.workspace_id]
        actions = list(post.approval_actions.all()[:5])
        items.append(
            {
                "workspace_id": str(post.workspace_id),
                "workspace_name": scope.workspace.name,
                "post": serialize_post(post, scope),
                "recent_actions": [
                    {
                        "action": a.action,
                        "comment": a.comment,
                        "user": a.user.display_name if a.user else None,
                        "created_at": a.created_at.isoformat(),
                    }
                    for a in actions
                ],
            }
        )
    return wrap_text(
        {
            "items": items,
            "limit": limit,
            "next_cursor": encode_offset_cursor(offset + limit) if has_more else None,
        }
    )


register_tool(
    Tool(
        name="list_approval_queue",
        category="approvals",
        title="List Approval Queue",
        description=(
            "List posts awaiting review, client sign-off, changes, or on hold across accessible workspaces, "
            "together with recent approval audit trail entries."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "status": {"type": "string", "enum": list(_APPROVAL_STATES)},
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": _APPROVAL_LIMIT_MAX,
                    "default": _APPROVAL_LIMIT_DEFAULT,
                },
                "cursor": {"type": "string"},
            },
            "additionalProperties": False,
        },
        handler=_list_approval_queue,
        read_only=True,
        idempotent=True,
    )
)


def _resolve_approval_target(post, scope: WorkspaceScope, args: dict[str, Any]):
    if not args.get("platform_post_id"):
        return post
    pp_uuid = parse_uuid(args["platform_post_id"], "platform_post_id")
    pp = post.platform_posts.select_related("social_account").filter(id=pp_uuid).first()
    if pp is None or (scope.allowlisted_account_ids and pp.social_account_id not in scope.allowlisted_account_ids):
        raise JsonRpcError(INVALID_PARAMS, "platform_post_id not found on this post")
    return pp


def _submit_post_for_review(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    if "post_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "post_id is required")
    post, scope = get_post_for_context(args, context, args["post_id"])
    require_perm(context, "create_posts", scope=scope)
    user = actor_user(context)
    if user is None:
        raise JsonRpcError(INVALID_PARAMS, "Approval actions require an active issuer user.")

    target = _resolve_approval_target(post, scope, args)
    result = submit_for_review(target, user, scope.workspace)
    if isinstance(result, list) and not result:
        raise JsonRpcError(INVALID_PARAMS, "No eligible draft/changes_requested/rejected channels to submit")
    post.refresh_from_db()
    return wrap_text(serialize_post(post, scope))


register_tool(
    Tool(
        name="submit_post_for_review",
        category="approvals",
        title="Submit Post for Review",
        description="Submit a draft or revised post (or single channel) for internal approval review. Requires create_posts.",
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "post_id": {"type": "string", "format": "uuid"},
                "platform_post_id": {"type": "string", "format": "uuid"},
            },
            "required": ["post_id"],
            "additionalProperties": False,
        },
        handler=_submit_post_for_review,
        required_permissions=("create_posts",),
    )
)


_REVIEW_DECISIONS = ("approve", "request_changes", "reject", "request_hold", "resume_hold")


def _review_post(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "approve_posts")
    if "post_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "post_id is required")
    decision = args.get("decision")
    if decision not in _REVIEW_DECISIONS:
        raise JsonRpcError(INVALID_PARAMS, f"decision must be one of {list(_REVIEW_DECISIONS)}")

    post, scope = get_post_for_context(args, context, args["post_id"])
    require_perm(context, "approve_posts", scope=scope)
    user = actor_user(context)
    if user is None:
        raise JsonRpcError(INVALID_PARAMS, "Approval actions require an active issuer user.")

    target = _resolve_approval_target(post, scope, args)
    comment = str(args.get("comment") or "")
    try:
        if decision == "approve":
            res = approve_post(target, user, scope.workspace, comment=comment)
        elif decision == "request_changes":
            res = request_changes(target, user, scope.workspace, comment)
        elif decision == "reject":
            res = reject_post(target, user, scope.workspace, comment)
        elif decision == "request_hold":
            res = request_hold(target, user, scope.workspace, comment)
        else:
            res = resume_hold(target, user, scope.workspace)
    except ValueError as exc:
        raise JsonRpcError(INVALID_PARAMS, str(exc)) from exc

    if isinstance(res, list) and not res:
        raise JsonRpcError(INVALID_PARAMS, f"No channels were eligible for decision '{decision}'")
    post.refresh_from_db()
    return wrap_text({"decision": decision, "post": serialize_post(post, scope)})


register_tool(
    Tool(
        name="review_post",
        category="approvals",
        title="Review / Approve Post",
        description=(
            "Execute an approval decision ('approve', 'request_changes', 'reject', 'request_hold', "
            "'resume_hold') on a post or single platform channel. Requires approve_posts."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "post_id": {"type": "string", "format": "uuid"},
                "platform_post_id": {"type": "string", "format": "uuid"},
                "decision": {"type": "string", "enum": list(_REVIEW_DECISIONS)},
                "comment": {"type": "string", "maxLength": 2000, "default": ""},
            },
            "required": ["post_id", "decision"],
            "additionalProperties": False,
        },
        handler=_review_post,
        required_permissions=("approve_posts",),
    )
)


def _add_post_comment(args: dict, context: dict[str, Any]) -> dict:
    if "post_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "post_id is required")
    body = str(args.get("body") or "").strip()
    if not body:
        raise JsonRpcError(INVALID_PARAMS, "body is required")
    visibility = args.get("visibility", "internal")
    if visibility not in ("internal", "external"):
        raise JsonRpcError(INVALID_PARAMS, "visibility must be 'internal' or 'external'")

    post, scope = get_post_for_context(args, context, args["post_id"])
    if visibility == "internal":
        require_perm(context, "create_posts", scope=scope)
    elif not (
        scope.effective_permissions.get("create_posts", False)
        or scope.effective_permissions.get("approve_posts", False)
    ):
        raise JsonRpcError(INVALID_PARAMS, "Permission denied: create_posts or approve_posts required")

    user = actor_user(context)
    if user is None:
        raise JsonRpcError(INVALID_PARAMS, "Commenting requires an active issuer user.")
    parent_id = parse_uuid(args["parent_id"], "parent_id") if args.get("parent_id") else None
    comment = create_comment(post, user, body, visibility, parent_id=parent_id)
    return wrap_text(
        {
            "id": str(comment.id),
            "post_id": str(comment.post_id),
            "visibility": comment.visibility,
            "body": comment.body,
            "author": user.display_name,
            "created_at": comment.created_at.isoformat(),
        }
    )


register_tool(
    Tool(
        name="add_post_comment",
        category="approvals",
        title="Comment on Post",
        description=(
            "Post an internal team comment or client-visible external review note (supports @mentions and threading). "
            "Internal comments require create_posts."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "post_id": {"type": "string", "format": "uuid"},
                "body": {"type": "string", "minLength": 1, "maxLength": 5000},
                "visibility": {"type": "string", "enum": ["internal", "external"], "default": "internal"},
                "parent_id": {"type": "string", "format": "uuid"},
            },
            "required": ["post_id", "body"],
            "additionalProperties": False,
        },
        handler=_add_post_comment,
        required_permissions=("create_posts",),
    )
)


# ---------------------------------------------------------------------------
# Intelligence
# ---------------------------------------------------------------------------


def build_intelligence_status_data(scope: WorkspaceScope, context: dict[str, Any]) -> dict[str, Any]:
    org = scope.workspace.organization
    user = actor_user(context)
    enabled = bool(getattr(settings, "INTELLIGENCE_ENABLED", False))
    sub = IntelligenceSubscription.objects.filter(organization=org).first()

    org_membership = OrgMembership.objects.filter(organization=org, user=user).first() if user else None
    can_use = bool(org_membership and has_org_permission(org_membership, "use_intelligence"))
    sub_active = bool(sub and sub.status == IntelligenceSubscription.Status.ACTIVE and sub.intelligence_api_key)
    recent_calls = IntelligenceUsageEvent.objects.filter(organization=org).count() if sub else 0
    return {
        "enabled": enabled,
        "organization_id": str(org.id),
        "organization_name": org.name,
        "has_permission": can_use,
        "subscription_status": sub.status if sub else "none",
        "plan_slug": sub.plan_slug if sub else "",
        "current_period_end": sub.current_period_end.isoformat() if sub and sub.current_period_end else None,
        "ready": enabled and can_use and sub_active,
        "local_usage_events": recent_calls,
        "operations": [
            "usage",
            "list_niches",
            "research_content_gaps",
            "score_packaging",
            "score_video_hook",
            "benchmark_channel",
            "benchmark_video",
        ],
    }


def _resolve_org_scope(args: dict, context: dict[str, Any]) -> WorkspaceScope:
    if args.get("workspace_id") or args.get("workspace_slug"):
        return resolve_scope(args, context)
    scopes = get_scopes(context)
    if not scopes:
        raise JsonRpcError(INVALID_PARAMS, "No accessible workspaces for this credential.")
    scope = next((s for s in scopes if s.is_default), scopes[0])
    return activate_scope(context, scope)


def _get_intelligence_status(args: dict, context: dict[str, Any]) -> dict:
    scope = _resolve_org_scope(args, context)
    return wrap_text(build_intelligence_status_data(scope, context))


register_tool(
    Tool(
        name="get_intelligence_status",
        category="intelligence",
        title="Get Intelligence Status",
        description=(
            "Check PunchyPea Intelligence subscription status, active plan, org permissions, and supported "
            "analysis operations for the organization."
        ),
        input_schema={
            "type": "object",
            "properties": {**WORKSPACE_TARGET_PROPERTIES},
            "additionalProperties": False,
        },
        handler=_get_intelligence_status,
        read_only=True,
        idempotent=True,
    )
)


_INTELLIGENCE_OPS = (
    "usage",
    "list_niches",
    "research_content_gaps",
    "score_packaging",
    "score_video_hook",
    "benchmark_channel",
    "benchmark_video",
)


def _intelligence_analyze(args: dict, context: dict[str, Any]) -> dict:
    scope = _resolve_org_scope(args, context)
    if not getattr(settings, "INTELLIGENCE_ENABLED", False):
        raise JsonRpcError(INVALID_PARAMS, "Intelligence is disabled on this deployment")

    user = actor_user(context)
    org = scope.workspace.organization
    org_membership = OrgMembership.objects.filter(organization=org, user=user).first() if user else None
    if not org_membership or not has_org_permission(org_membership, "use_intelligence"):
        raise JsonRpcError(INVALID_PARAMS, "Permission denied: use_intelligence")

    sub = IntelligenceSubscription.objects.filter(organization=org).first()
    if sub is None or sub.status != IntelligenceSubscription.Status.ACTIVE or not sub.intelligence_api_key:
        raise JsonRpcError(INVALID_PARAMS, "No active Intelligence subscription for this organization")

    op = args.get("operation")
    if op not in _INTELLIGENCE_OPS:
        raise JsonRpcError(INVALID_PARAMS, f"operation must be one of {list(_INTELLIGENCE_OPS)}")

    client = IntelligenceAPIClient(sub.intelligence_api_key)
    t0 = time.monotonic()
    try:
        if op == "usage":
            res = client.usage()
        elif op == "list_niches":
            res = client.list_niches()
        elif op == "research_content_gaps":
            niche = str(args.get("niche") or "").strip()
            if not niche:
                raise JsonRpcError(INVALID_PARAMS, "niche is required for research_content_gaps")
            res = client.research_content_gaps(
                niche=niche,
                gap_type=args.get("gap_type"),
                limit=int(args.get("limit") or 20),
                min_score=int(args.get("min_score") or 0),
            )
        elif op == "score_packaging":
            if not any(args.get(k) for k in ("title", "thumbnail_url", "channel_url")):
                raise JsonRpcError(INVALID_PARAMS, "Provide at least one of title, thumbnail_url, or channel_url")
            res = client.score_packaging(
                title=args.get("title"),
                thumbnail_url=args.get("thumbnail_url"),
                channel_url=args.get("channel_url"),
            )
        elif op == "score_video_hook":
            yt_url = str(args.get("youtube_url") or "").strip()
            if not yt_url:
                raise JsonRpcError(INVALID_PARAMS, "youtube_url is required for score_video_hook")
            res = client.score_video_hook(youtube_url=yt_url)
        elif op == "benchmark_channel":
            url = str(args.get("url") or "").strip()
            if not url:
                raise JsonRpcError(INVALID_PARAMS, "url is required for benchmark_channel")
            res = client.benchmark_channel(url=url)
        else:
            url = str(args.get("url") or "").strip()
            if not url:
                raise JsonRpcError(INVALID_PARAMS, "url is required for benchmark_video")
            res = client.benchmark_video(url=url)
    except IntelligenceClientError as exc:
        raise JsonRpcError(INVALID_PARAMS, f"Intelligence request failed: {exc}") from exc

    latency_ms = int((time.monotonic() - t0) * 1000)
    IntelligenceUsageEvent.objects.create(
        organization=org,
        workspace=scope.workspace,
        user=user,
        endpoint=f"mcp:{op}",
        status_code=200,
        latency_ms=latency_ms,
    )
    return wrap_text({"operation": op, "organization_id": str(org.id), "result": res})


register_tool(
    Tool(
        name="intelligence_analyze",
        category="intelligence",
        title="Run Intelligence Analysis",
        description=(
            "Run YouTube Intelligence operations ('score_packaging', 'score_video_hook', "
            "'benchmark_channel', 'benchmark_video', 'research_content_gaps', 'list_niches', 'usage'). "
            "Requires an active org Intelligence subscription and use_intelligence permission."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "operation": {"type": "string", "enum": list(_INTELLIGENCE_OPS)},
                "title": {"type": "string"},
                "thumbnail_url": {"type": "string"},
                "channel_url": {"type": "string"},
                "youtube_url": {"type": "string"},
                "url": {"type": "string"},
                "niche": {"type": "string"},
                "gap_type": {"type": "array", "items": {"type": "string"}},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
                "min_score": {"type": "integer", "minimum": 0, "default": 0},
            },
            "required": ["operation"],
            "additionalProperties": False,
        },
        handler=_intelligence_analyze,
        open_world=True,
    )
)
