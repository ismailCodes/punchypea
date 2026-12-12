"""Concrete MCP tool implementations (core publishing, media, analytics, inbox).

Domain tool packs live in focused sibling modules imported at the bottom of
this module (`handlers_workspaces`, `handlers_boards`, `handlers_composer`,
`handlers_ops`). Every tool delegates to the same service-layer functions and
multi-workspace RBAC / allowlist resolution (`apps.mcp.context`) that the REST
API uses so the two surfaces cannot drift.
"""

from __future__ import annotations

from typing import Any

from django.db.models import Exists, OuterRef, Q
from ninja.errors import HttpError

from apps.analytics.api_builders import build_account_analytics, build_post_analytics
from apps.api.limits import check_platform_quota
from apps.api.pagination import encode_offset_cursor
from apps.api.scoping import get_accessible_scopes
from apps.composer.models import PlatformPost
from apps.composer.services import create_post, transition_platform_post
from apps.inbox.models import InboxMessage, InboxReply
from apps.inbox.services import (
    ReplyStateError,
    create_reply_draft,
    discard_reply_draft,
    send_reply_now,
    update_reply_draft,
)
from apps.mcp.context import (
    WORKSPACE_TARGET_PROPERTIES,
    activate_scope,
    actor_user,
    filter_scopes_by_perm,
    get_post_for_context,
    parse_iso_datetime,
    parse_pagination,
    parse_tags_list,
    parse_uuid,
    precheck_perm,
    require_perm,
    resolve_allowed_account,
    resolve_candidates,
    resolve_list_scopes,
    resolve_media_folder,
    resolve_scope,
    serialize_media,
    serialize_post,
    visible_media_qs_for_scopes,
    visible_posts_qs_for_scopes,
    wrap_text,
)
from apps.mcp.protocol import INVALID_PARAMS, JsonRpcError
from apps.mcp.tools import Tool, register_tool

# Preserve backwards-compatible helper bindings used by existing unit tests.
_wrap_text = wrap_text
_require_perm = require_perm
_parse_uuid = parse_uuid
_parse_iso_datetime = parse_iso_datetime
_serialize_media = serialize_media


def _resolve_inbox_candidates(api_key, *, args: dict[str, Any] | None = None, context: dict[str, Any] | None = None):
    if context is not None:
        return resolve_candidates(args or {}, context)
    return get_accessible_scopes(api_key)


def _visible_inbox_qs_for_scopes(scopes):
    clauses = Q()
    any_clause = False
    for scope in scopes:
        allowed_ids = list(scope.allowlisted_account_ids)
        if allowed_ids:
            clauses |= Q(workspace_id=scope.workspace.id, social_account_id__in=allowed_ids)
            any_clause = True
    if not any_clause:
        return InboxMessage.objects.none()
    return InboxMessage.objects.filter(clauses).select_related("social_account")


def _get_inbox_message_for_key(
    api_key,
    message_id_str: str,
    *,
    args: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
) -> InboxMessage:
    message_id = _parse_uuid(message_id_str, "message_id")
    candidates = _resolve_inbox_candidates(api_key, args=args, context=context)
    try:
        message = _visible_inbox_qs_for_scopes(candidates).prefetch_related("replies__author").get(id=message_id)
    except InboxMessage.DoesNotExist as exc:
        raise JsonRpcError(INVALID_PARAMS, "Inbox message not found") from exc
    if context is not None:
        scope = next(s for s in candidates if s.workspace.id == message.workspace_id)
        activate_scope(context, scope)
    return message


def _get_inbox_reply_for_key(
    api_key,
    reply_id_str: str,
    *,
    args: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
) -> InboxReply:
    reply_id = _parse_uuid(reply_id_str, "reply_id")
    candidates = _resolve_inbox_candidates(api_key, args=args, context=context)
    clauses = Q()
    any_clause = False
    for scope in candidates:
        allowed_ids = list(scope.allowlisted_account_ids)
        if allowed_ids:
            clauses |= Q(
                inbox_message__workspace_id=scope.workspace.id, inbox_message__social_account_id__in=allowed_ids
            )
            any_clause = True
    if not any_clause:
        raise JsonRpcError(INVALID_PARAMS, "Reply not found")
    try:
        reply = (
            InboxReply.objects.select_related("inbox_message", "inbox_message__social_account", "author")
            .filter(clauses)
            .get(id=reply_id)
        )
    except InboxReply.DoesNotExist as exc:
        raise JsonRpcError(INVALID_PARAMS, "Reply not found") from exc
    if context is not None:
        scope = next(s for s in candidates if s.workspace.id == reply.inbox_message.workspace_id)
        activate_scope(context, scope)
    return reply


def _serialize_inbox_message(message: InboxMessage) -> dict:
    from apps.api.schemas import InboxMessageResponse

    return InboxMessageResponse.from_message(message, include_replies=True).model_dump(mode="json")


def _serialize_inbox_reply(reply: InboxReply) -> dict:
    from apps.api.schemas import InboxReplyResponse

    return InboxReplyResponse.from_reply(reply).model_dump(mode="json")


# ---------------------------------------------------------------------------
# Tool: list_accounts
# ---------------------------------------------------------------------------


def _list_accounts(args: dict, context: dict[str, Any]) -> dict:
    from apps.api.schemas import AccountSummary

    scopes = resolve_list_scopes(args, context)
    seen: set = set()
    accounts: list[dict[str, Any]] = []
    for scope in scopes:
        for sa in scope.allowlisted_accounts:
            if sa.id not in seen:
                seen.add(sa.id)
                accounts.append(AccountSummary.from_social_account(sa).model_dump(mode="json"))
    return wrap_text({"accounts": accounts})


register_tool(
    Tool(
        name="list_accounts",
        category="accounts",
        title="List Social Accounts",
        description=(
            "List the social media accounts this credential is allowed to act on. "
            "Returns id, workspace_id, platform, account_name, account_handle, connection_status, char_limit, "
            "escaped_chars, needs_title, supports_first_comment, requires_video, and requires_media. "
            "Optionally pass workspace_id or workspace_slug to filter to a single workspace."
        ),
        input_schema={
            "type": "object",
            "properties": {**WORKSPACE_TARGET_PROPERTIES},
            "additionalProperties": False,
        },
        handler=_list_accounts,
        read_only=True,
        idempotent=True,
        example_prompt="List all connected social accounts I can publish to across my workspaces.",
    )
)


# ---------------------------------------------------------------------------
# Tool: create_draft
# ---------------------------------------------------------------------------


def _create_draft(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    if "social_account_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "social_account_id is required")
    if "caption" not in args:
        raise JsonRpcError(INVALID_PARAMS, "caption is required")
    sa, scope = resolve_allowed_account(args, context, args["social_account_id"])
    require_perm(context, "create_posts", scope=scope)
    proposed_publish_at = None
    if args.get("proposed_publish_at") is not None:
        proposed_publish_at = parse_iso_datetime(args["proposed_publish_at"], "proposed_publish_at")
    try:
        post = create_post(
            workspace=scope.workspace,
            social_account=sa,
            caption=args["caption"],
            title=args.get("title", ""),
            first_comment=args.get("first_comment", ""),
            internal_notes=args.get("internal_notes", ""),
            media_asset_ids=args.get("media_asset_ids") or [],
            proposed_publish_at=proposed_publish_at,
            author=actor_user(context),
            status="draft",
        )
    except ValueError as exc:
        raise JsonRpcError(INVALID_PARAMS, str(exc)) from exc
    return wrap_text(serialize_post(post, scope))


register_tool(
    Tool(
        name="create_draft",
        category="publishing",
        title="Create Draft Post",
        description=(
            "Create a draft post against a connected account. The draft is saved but not "
            "queued for publishing; call schedule_draft or update_draft later to refine or publish. "
            "Optionally record a non-binding proposed_publish_at suggestion."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "social_account_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "ID of a SocialAccount in this key's allowlist (see list_accounts).",
                },
                "caption": {"type": "string", "maxLength": 10000},
                "title": {"type": "string", "default": "", "maxLength": 255},
                "first_comment": {
                    "type": "string",
                    "default": "",
                    "description": "Optional comment auto-posted after the main post.",
                },
                "internal_notes": {
                    "type": "string",
                    "default": "",
                    "maxLength": 10000,
                    "description": "Private team-only note. Never published to any platform.",
                },
                "media_asset_ids": {
                    "type": "array",
                    "items": {"type": "string", "format": "uuid"},
                    "default": [],
                    "description": "MediaAsset UUIDs already uploaded to the workspace's media library.",
                },
                "proposed_publish_at": {
                    "type": "string",
                    "description": (
                        "Optional ISO-8601 UTC suggested publish time (e.g. 2026-06-01T14:00:00Z). "
                        "A non-binding draft hint shown in the drafts/approval views — stored as-is, "
                        "not validated against the future, and never queued for publishing."
                    ),
                },
            },
            "required": ["social_account_id", "caption"],
            "additionalProperties": False,
        },
        handler=_create_draft,
        required_permissions=("create_posts",),
        example_prompt="Create a YouTube draft for my teaser video with internal production notes.",
    )
)


# ---------------------------------------------------------------------------
# Tool: schedule_post
# ---------------------------------------------------------------------------


def _schedule_post(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    precheck_perm(args, context, "publish_directly")
    if "social_account_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "social_account_id is required")
    if "caption" not in args:
        raise JsonRpcError(INVALID_PARAMS, "caption is required")
    if "scheduled_at" not in args:
        raise JsonRpcError(INVALID_PARAMS, "scheduled_at is required (ISO 8601)")
    scheduled_at = parse_iso_datetime(args["scheduled_at"], "scheduled_at")
    sa, scope = resolve_allowed_account(args, context, args["social_account_id"])
    require_perm(context, "create_posts", scope=scope)
    require_perm(context, "publish_directly", scope=scope)
    try:
        check_platform_quota(sa)
    except HttpError as exc:
        raise JsonRpcError(
            INVALID_PARAMS,
            f"Per-platform daily quota reached for {sa.platform}: {exc.message}",
        ) from exc
    try:
        post = create_post(
            workspace=scope.workspace,
            social_account=sa,
            caption=args["caption"],
            title=args.get("title", ""),
            first_comment=args.get("first_comment", ""),
            internal_notes=args.get("internal_notes", ""),
            media_asset_ids=args.get("media_asset_ids") or [],
            scheduled_at=scheduled_at,
            author=actor_user(context),
            status="scheduled",
        )
    except ValueError as exc:
        raise JsonRpcError(INVALID_PARAMS, str(exc)) from exc
    return wrap_text(serialize_post(post, scope))


register_tool(
    Tool(
        name="schedule_post",
        category="publishing",
        title="Schedule Post",
        description=(
            "Create a post and schedule it to publish at a specific UTC timestamp. "
            "The publisher polls every ~15s and will fire the post once the time elapses. "
            "Refused when the post can't publish: accounts with requires_video need a video in "
            "media_asset_ids, those with requires_media need at least one media item, and "
            "Pinterest needs a board, which only the composer can set (use create_draft for Pinterest)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "social_account_id": {"type": "string", "format": "uuid"},
                "caption": {"type": "string", "maxLength": 10000},
                "scheduled_at": {
                    "type": "string",
                    "description": "ISO 8601 UTC timestamp (e.g. 2026-06-01T14:00:00Z)",
                },
                "title": {"type": "string", "default": "", "maxLength": 255},
                "first_comment": {"type": "string", "default": ""},
                "internal_notes": {
                    "type": "string",
                    "default": "",
                    "maxLength": 10000,
                    "description": "Private team-only note. Never published to any platform.",
                },
                "media_asset_ids": {
                    "type": "array",
                    "items": {"type": "string", "format": "uuid"},
                    "default": [],
                },
            },
            "required": ["social_account_id", "caption", "scheduled_at"],
            "additionalProperties": False,
        },
        handler=_schedule_post,
        open_world=True,
        required_permissions=("create_posts", "publish_directly"),
        example_prompt="Schedule our release announcement post on LinkedIn for next Tuesday at 14:00 UTC.",
    )
)


# ---------------------------------------------------------------------------
# Tool: get_post
# ---------------------------------------------------------------------------


def _get_post(args: dict, context: dict[str, Any]) -> dict:
    if "post_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "post_id is required")
    post, scope = get_post_for_context(args, context, args["post_id"])
    return wrap_text(serialize_post(post, scope))


register_tool(
    Tool(
        name="get_post",
        category="publishing",
        title="Get Post",
        description=(
            "Retrieve a post by ID, including aggregate status and per-platform child state. "
            "Returns 'Post not found' for posts outside this credential's workspace/account scope."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "post_id": {"type": "string", "format": "uuid"},
            },
            "required": ["post_id"],
            "additionalProperties": False,
        },
        handler=_get_post,
        read_only=True,
        idempotent=True,
    )
)


# ---------------------------------------------------------------------------
# Tool: list_posts
# ---------------------------------------------------------------------------


_MCP_POST_LIMIT_DEFAULT = 50
_MCP_POST_LIMIT_MAX = 100


def _list_posts(args: dict, context: dict[str, Any]) -> dict:
    api_key = context["api_key"]
    status = args.get("status")
    if status is not None and status not in PlatformPost.Status.values:
        raise JsonRpcError(INVALID_PARAMS, f"status must be one of {', '.join(PlatformPost.Status.values)}")

    limit, offset = parse_pagination(args, default_limit=_MCP_POST_LIMIT_DEFAULT, max_limit=_MCP_POST_LIMIT_MAX)
    scopes = resolve_list_scopes(args, context)
    scope_by_ws = {s.workspace.id: s for s in scopes}

    qs = visible_posts_qs_for_scopes(api_key, scopes).prefetch_related("platform_posts__social_account")
    if status:
        qs = qs.filter(Exists(PlatformPost.objects.filter(post_id=OuterRef("pk"), status=status)))
    qs = qs.order_by("-created_at", "id")

    rows = list(qs[offset : offset + limit + 1])
    has_more = len(rows) > limit
    rows = rows[:limit]
    return wrap_text(
        {
            "posts": [serialize_post(post, scope_by_ws[post.workspace_id]) for post in rows],
            "limit": limit,
            "next_cursor": encode_offset_cursor(offset + limit) if has_more else None,
        }
    )


register_tool(
    Tool(
        name="list_posts",
        category="publishing",
        title="List Posts",
        description=(
            "List posts across accessible workspaces (or filter to one workspace via workspace_id / workspace_slug), "
            "newest first. Only posts whose platform targets are allowed for this credential are returned."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "status": {
                    "type": "string",
                    "enum": list(PlatformPost.Status.values),
                    "description": "Optional per-platform status; a post matches if any target has it.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": _MCP_POST_LIMIT_MAX,
                    "default": _MCP_POST_LIMIT_DEFAULT,
                },
                "cursor": {
                    "type": "string",
                    "description": "Opaque cursor from a previous call's `next_cursor`.",
                },
            },
            "additionalProperties": False,
        },
        handler=_list_posts,
        read_only=True,
        idempotent=True,
        example_prompt="List all draft and scheduled posts across my accessible workspaces.",
    )
)


# ---------------------------------------------------------------------------
# Tool: cancel_post
# ---------------------------------------------------------------------------


def _cancel_post(args: dict, context: dict[str, Any]) -> dict:
    from django.db import transaction

    precheck_perm(args, context, "create_posts")
    if "post_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "post_id is required")
    post, scope = get_post_for_context(args, context, args["post_id"])
    require_perm(context, "create_posts", scope=scope)
    scheduled = [pp for pp in post.platform_posts.all() if pp.status == "scheduled"]
    if not scheduled:
        raise JsonRpcError(INVALID_PARAMS, "No scheduled platform posts to cancel")
    with transaction.atomic():
        for pp in scheduled:
            try:
                transition_platform_post(pp, "draft")
            except ValueError as exc:
                raise JsonRpcError(INVALID_PARAMS, str(exc)) from exc
    post.refresh_from_db()
    return wrap_text(serialize_post(post, scope))


register_tool(
    Tool(
        name="cancel_post",
        category="publishing",
        title="Cancel Scheduled Post",
        description=(
            "Cancel a scheduled post, transitioning it back to draft. "
            "No-op error if there are no scheduled children to cancel."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "post_id": {"type": "string", "format": "uuid"},
            },
            "required": ["post_id"],
            "additionalProperties": False,
        },
        handler=_cancel_post,
        required_permissions=("create_posts",),
    )
)


# ---------------------------------------------------------------------------
# Tool: schedule_draft
# ---------------------------------------------------------------------------


def _schedule_draft(args: dict, context: dict[str, Any]) -> dict:
    from django.db import transaction

    precheck_perm(args, context, "create_posts")
    precheck_perm(args, context, "publish_directly")
    if "post_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "post_id is required")
    if "scheduled_at" not in args:
        raise JsonRpcError(INVALID_PARAMS, "scheduled_at is required (ISO 8601)")
    scheduled_at = parse_iso_datetime(args["scheduled_at"], "scheduled_at")

    post, scope = get_post_for_context(args, context, args["post_id"])
    require_perm(context, "create_posts", scope=scope)
    require_perm(context, "publish_directly", scope=scope)
    drafts = [pp for pp in post.platform_posts.all() if pp.status == "draft"]
    if not drafts:
        raise JsonRpcError(INVALID_PARAMS, "No draft platform posts to schedule")

    for pp in drafts:
        try:
            check_platform_quota(pp.social_account)
        except HttpError as exc:
            raise JsonRpcError(
                INVALID_PARAMS,
                f"Per-platform daily quota reached for {pp.social_account.platform}: {exc.message}",
            ) from exc

    with transaction.atomic():
        for pp in drafts:
            try:
                transition_platform_post(pp, "scheduled", scheduled_at=scheduled_at)
            except ValueError as exc:
                raise JsonRpcError(INVALID_PARAMS, str(exc)) from exc
    post.refresh_from_db()
    return wrap_text(serialize_post(post, scope))


register_tool(
    Tool(
        name="schedule_draft",
        category="publishing",
        title="Schedule Existing Draft",
        description=(
            "Schedule an existing draft post — transitions every draft child to scheduled "
            "at the given UTC timestamp. Requires both create_posts and publish_directly."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "post_id": {"type": "string", "format": "uuid"},
                "scheduled_at": {
                    "type": "string",
                    "description": "ISO 8601 UTC timestamp (e.g. 2026-06-01T14:00:00Z)",
                },
            },
            "required": ["post_id", "scheduled_at"],
            "additionalProperties": False,
        },
        handler=_schedule_draft,
        open_world=True,
        required_permissions=("create_posts", "publish_directly"),
    )
)


# ---------------------------------------------------------------------------
# Media tools: search_media, get_media, upload_media, presigned upload
# ---------------------------------------------------------------------------


_MCP_MEDIA_LIMIT_DEFAULT = 20
_MCP_MEDIA_LIMIT_MAX = 100
_MCP_UPLOAD_MAX_BYTES = 1024 * 1024  # 1 MB raw

_MCP_PRESIGN_LOCAL_MODE_MSG = (
    "Presigned upload is not available on this deployment's storage. Use "
    "upload_media (base64, <=1 MB) or POST /api/v1/media/ (multipart) instead."
)


def _search_media(args: dict, context: dict[str, Any]) -> dict:
    from apps.media_library.models import MediaAsset

    scopes = resolve_list_scopes(args, context)
    query = args.get("query") or None
    media_type = args.get("media_type") or None
    tags = args.get("tags") or []
    folder_id_raw = args.get("folder_id") or None
    is_starred = args.get("is_starred")
    limit = int(args.get("limit") or _MCP_MEDIA_LIMIT_DEFAULT)
    if limit < 1 or limit > _MCP_MEDIA_LIMIT_MAX:
        raise JsonRpcError(INVALID_PARAMS, f"limit must be between 1 and {_MCP_MEDIA_LIMIT_MAX}")

    qs = MediaAsset.objects.with_last_used_at(visible_media_qs_for_scopes(scopes)).filter(processing_status="completed")
    if media_type:
        qs = qs.filter(media_type=media_type)
    if folder_id_raw:
        qs = qs.filter(folder_id=parse_uuid(folder_id_raw, "folder_id"))
    if is_starred is not None:
        qs = qs.filter(is_starred=bool(is_starred))
    if isinstance(tags, list):
        for tag in tags:
            if not isinstance(tag, str):
                raise JsonRpcError(INVALID_PARAMS, "tags must be a list of strings")
            qs = qs.filter(tags__contains=[tag])
    if query:
        qs = MediaAsset.objects.search(query, queryset=qs)

    qs = qs.order_by("-created_at", "id")[:limit]
    return wrap_text({"items": [serialize_media(a) for a in qs]})


register_tool(
    Tool(
        name="search_media",
        category="media",
        title="Search Media Library",
        description=(
            "Find media assets already uploaded across accessible workspaces (and shared org folders). "
            "Defaults to the 20 most recent completed assets."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "query": {
                    "type": "string",
                    "description": "Optional substring match on filename and tags.",
                },
                "media_type": {
                    "type": "string",
                    "enum": ["image", "video", "gif", "document"],
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "All tags must match (AND semantics).",
                },
                "folder_id": {"type": "string", "format": "uuid"},
                "is_starred": {"type": "boolean"},
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": _MCP_MEDIA_LIMIT_MAX,
                    "default": _MCP_MEDIA_LIMIT_DEFAULT,
                },
            },
            "additionalProperties": False,
        },
        handler=_search_media,
        read_only=True,
        idempotent=True,
    )
)


def _get_media(args: dict, context: dict[str, Any]) -> dict:
    from apps.media_library.models import MediaAsset

    if "media_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "media_id is required")
    media_id = parse_uuid(args["media_id"], "media_id")
    candidates = resolve_candidates(args, context)
    qs = MediaAsset.objects.with_last_used_at(visible_media_qs_for_scopes(candidates))
    try:
        asset = qs.get(id=media_id)
    except MediaAsset.DoesNotExist as exc:
        raise JsonRpcError(INVALID_PARAMS, "Media asset not found") from exc
    if asset.workspace_id:
        scope = next(s for s in candidates if s.workspace.id == asset.workspace_id)
        activate_scope(context, scope)
    return wrap_text(serialize_media(asset))


register_tool(
    Tool(
        name="get_media",
        category="media",
        title="Get Media Asset",
        description=(
            "Retrieve a single media asset by ID. Use this to poll an upload's processing_status "
            "until it transitions from 'pending' to 'completed'."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "media_id": {"type": "string", "format": "uuid"},
            },
            "required": ["media_id"],
            "additionalProperties": False,
        },
        handler=_get_media,
        read_only=True,
        idempotent=True,
    )
)


def _upload_media(args: dict, context: dict[str, Any]) -> dict:
    import base64
    import binascii

    from django.core.exceptions import ValidationError
    from django.core.files.uploadedfile import SimpleUploadedFile

    from apps.media_library.quotas import StorageQuotaExceededError
    from apps.media_library.services import create_asset as media_create_asset

    precheck_perm(args, context, "upload_media")
    if "filename" not in args:
        raise JsonRpcError(INVALID_PARAMS, "filename is required")
    if "content_base64" not in args:
        raise JsonRpcError(INVALID_PARAMS, "content_base64 is required")

    filename = args["filename"]
    if not isinstance(filename, str) or not filename.strip():
        raise JsonRpcError(INVALID_PARAMS, "filename must be a non-empty string")

    try:
        raw = base64.b64decode(args["content_base64"], validate=True)
    except (ValueError, binascii.Error) as exc:
        raise JsonRpcError(INVALID_PARAMS, "content_base64 is not valid base64") from exc

    if len(raw) > _MCP_UPLOAD_MAX_BYTES:
        raise JsonRpcError(
            INVALID_PARAMS,
            (
                f"MCP upload limit is {_MCP_UPLOAD_MAX_BYTES // 1024 // 1024} MB. "
                "Use POST /api/v1/media/ (multipart) for larger files."
            ),
        )

    scope = resolve_scope(args, context, require_explicit_if_multi=True)
    require_perm(context, "upload_media", scope=scope)
    workspace = scope.workspace

    content_type = args.get("content_type") or "application/octet-stream"
    uploaded = SimpleUploadedFile(name=filename, content=raw, content_type=content_type)
    folder = resolve_media_folder(workspace, args)
    tags = parse_tags_list(args)

    try:
        asset = media_create_asset(
            organization=workspace.organization,
            workspace=workspace,
            uploaded_file=uploaded,
            uploaded_by=actor_user(context),
            folder=folder,
            alt_text=args.get("alt_text", "") or "",
            title=args.get("title", "") or "",
            tags=tags,
        )
    except StorageQuotaExceededError as exc:
        raise JsonRpcError(
            INVALID_PARAMS,
            f"Storage quota exceeded: used={exc.used} limit={exc.limit} attempted={exc.attempted}",
        ) from exc
    except ValidationError as exc:
        raise JsonRpcError(INVALID_PARAMS, "; ".join(getattr(exc, "messages", [str(exc)]))) from exc

    from apps.media_library.tasks import process_media_asset

    process_media_asset(str(asset.id))
    return wrap_text(serialize_media(asset))


register_tool(
    Tool(
        name="upload_media",
        category="media",
        title="Upload Media (Base64)",
        description=(
            "Upload a small media file (<=1 MB raw / ~1.3 MB base64) via base64. "
            "Multi-workspace keys must pass workspace_id or workspace_slug."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "filename": {"type": "string", "maxLength": 255},
                "content_base64": {
                    "type": "string",
                    "description": "Base64-encoded file content. Decoded size must be <=1 MB.",
                },
                "content_type": {"type": "string"},
                "alt_text": {"type": "string", "maxLength": 2000},
                "title": {"type": "string", "maxLength": 255},
                "folder_id": {"type": "string", "format": "uuid"},
                "tags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["filename", "content_base64"],
            "additionalProperties": False,
        },
        handler=_upload_media,
        required_permissions=("upload_media",),
    )
)


def _request_media_upload(args: dict, context: dict[str, Any]) -> dict:
    from apps.media_library.services import create_pending_upload
    from apps.media_library.storage import supports_presigned_post
    from apps.media_library.validators import ALL_ALLOWED_MIMES

    precheck_perm(args, context, "upload_media")
    if not supports_presigned_post():
        raise JsonRpcError(INVALID_PARAMS, _MCP_PRESIGN_LOCAL_MODE_MSG)

    filename = args.get("filename")
    if not isinstance(filename, str) or not filename.strip():
        raise JsonRpcError(INVALID_PARAMS, "filename must be a non-empty string")
    media_type = args["media_type"]
    content_type = args.get("content_type") or "application/octet-stream"
    if content_type != "application/octet-stream" and content_type not in ALL_ALLOWED_MIMES:
        raise JsonRpcError(
            INVALID_PARAMS,
            "content_type must be one of " + ", ".join(sorted(ALL_ALLOWED_MIMES)) + " (or omitted).",
        )

    scope = resolve_scope(args, context, require_explicit_if_multi=True)
    require_perm(context, "upload_media", scope=scope)
    workspace = scope.workspace
    pending, presigned = create_pending_upload(
        organization=workspace.organization,
        workspace=workspace,
        created_by=actor_user(context),
        declared_filename=filename,
        content_type=content_type,
        requested_media_type=media_type,
    )
    return wrap_text(
        {
            "upload_id": str(pending.id),
            "workspace_id": str(workspace.id),
            "method": presigned["method"],
            "url": presigned["url"],
            "fields": presigned["fields"],
            "max_bytes": pending.max_bytes,
            "expires_at": pending.expires_at.isoformat(),
            "instructions": (
                "Upload the raw bytes to 'url' as a multipart/form-data POST: send every "
                "key/value in 'fields' as form fields, then a final 'file' field holding the "
                "binary body. Then call finalize_media_upload with this upload_id."
            ),
        }
    )


def _finalize_media_upload(args: dict, context: dict[str, Any]) -> dict:
    from django.core.exceptions import ValidationError
    from django.db import transaction
    from django.utils import timezone

    from apps.media_library.models import MediaAsset, PendingUpload
    from apps.media_library.quotas import StorageQuotaExceededError
    from apps.media_library.services import inspect_uploaded_object, register_uploaded_asset
    from apps.media_library.storage import supports_presigned_post
    from apps.media_library.tasks import process_media_asset

    precheck_perm(args, context, "upload_media")
    if not supports_presigned_post():
        raise JsonRpcError(INVALID_PARAMS, _MCP_PRESIGN_LOCAL_MODE_MSG)

    upload_id = parse_uuid(args.get("upload_id"), "upload_id")
    candidates = resolve_candidates(args, context)
    ws_ids = [s.workspace.id for s in candidates]

    pending = PendingUpload.objects.filter(id=upload_id, workspace_id__in=ws_ids).first()
    if pending is None:
        raise JsonRpcError(INVALID_PARAMS, "Upload not found")

    scope = next(s for s in candidates if s.workspace.id == pending.workspace_id)
    activate_scope(context, scope)
    require_perm(context, "upload_media", scope=scope)
    workspace = scope.workspace

    folder = resolve_media_folder(workspace, args)
    tags = parse_tags_list(args)

    if pending.finalized_at:
        if pending.media_asset_id is None:
            raise JsonRpcError(INVALID_PARAMS, "This upload was already finalized; its media asset no longer exists.")
        asset = pending.media_asset
    else:
        if pending.expires_at < timezone.now():
            raise JsonRpcError(INVALID_PARAMS, "This upload request has expired; request a new one.")
        try:
            inspected = inspect_uploaded_object(pending)
        except FileNotFoundError as exc:
            raise JsonRpcError(INVALID_PARAMS, str(exc)) from exc
        except StorageQuotaExceededError as exc:
            raise JsonRpcError(
                INVALID_PARAMS,
                f"Storage quota exceeded: used={exc.used} limit={exc.limit} attempted={exc.attempted}",
            ) from exc
        except ValidationError as exc:
            raise JsonRpcError(INVALID_PARAMS, "; ".join(getattr(exc, "messages", [str(exc)]))) from exc

        with transaction.atomic():
            locked = PendingUpload.objects.select_for_update().get(id=upload_id, workspace_id=workspace.id)
            if locked.finalized_at and locked.media_asset_id:
                asset = locked.media_asset
            else:
                asset = register_uploaded_asset(
                    pending=locked,
                    inspected=inspected,
                    uploaded_by=actor_user(context),
                    folder=folder,
                    alt_text=args.get("alt_text", "") or "",
                    title=args.get("title", "") or "",
                    tags=tags,
                )
                locked.finalized_at = timezone.now()
                locked.media_asset = asset
                locked.save(update_fields=["finalized_at", "media_asset"])

    assert asset is not None
    if asset.processing_status == MediaAsset.ProcessingStatus.PENDING:
        process_media_asset(str(asset.id))
    return wrap_text(serialize_media(asset))


register_tool(
    Tool(
        name="request_media_upload",
        category="media",
        title="Request Presigned Upload",
        description=(
            "Step 1 of uploading large media (>1 MB) over MCP: returns a short-lived presigned POST. "
            "Multi-workspace keys must pass workspace_id or workspace_slug."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "filename": {"type": "string", "maxLength": 255},
                "media_type": {
                    "type": "string",
                    "enum": ["image", "video", "gif", "document"],
                    "description": "Used only to size the upload cap; the stored type is re-sniffed at finalize.",
                },
                "content_type": {"type": "string", "description": "MIME type the client will send (e.g. video/mp4)."},
            },
            "required": ["filename", "media_type"],
            "additionalProperties": False,
        },
        handler=_request_media_upload,
        required_permissions=("upload_media",),
    )
)


register_tool(
    Tool(
        name="finalize_media_upload",
        category="media",
        title="Finalize Presigned Upload",
        description=(
            "Step 2 of a presigned upload: validates the stored object (MIME magic bytes, storage quota) "
            "and registers the MediaAsset. Idempotent on retry."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "upload_id": {"type": "string", "format": "uuid"},
                "alt_text": {"type": "string", "maxLength": 2000},
                "title": {"type": "string", "maxLength": 255},
                "folder_id": {"type": "string", "format": "uuid"},
                "tags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["upload_id"],
            "additionalProperties": False,
        },
        handler=_finalize_media_upload,
        idempotent=True,
        required_permissions=("upload_media",),
    )
)


# ---------------------------------------------------------------------------
# Tools: get_account_analytics & get_post_analytics
# ---------------------------------------------------------------------------


def _get_account_analytics(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "view_analytics")
    if "account_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "account_id is required")
    days_raw = args.get("days", 30)
    if not isinstance(days_raw, int) or isinstance(days_raw, bool) or days_raw < 7 or days_raw > 90:
        raise JsonRpcError(INVALID_PARAMS, "days must be an integer between 7 and 90")
    sa, scope = resolve_allowed_account(args, context, args["account_id"])
    require_perm(context, "view_analytics", scope=scope)
    return wrap_text(build_account_analytics(sa, days_raw).model_dump(mode="json"))


register_tool(
    Tool(
        name="get_account_analytics",
        category="analytics",
        title="Get Account Analytics",
        description=(
            "Read a channel's analytics summary over a rolling window (7-90 days): KPI metrics, "
            "engagement rate where supported, daily sparklines, and follower growth. "
            "Requires the view_analytics permission."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "account_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "SocialAccount ID. Must be in this credential's allowlist.",
                },
                "days": {
                    "type": "integer",
                    "minimum": 7,
                    "maximum": 90,
                    "default": 30,
                    "description": "Rolling window size in days (7-90).",
                },
            },
            "required": ["account_id"],
            "additionalProperties": False,
        },
        handler=_get_account_analytics,
        read_only=True,
        idempotent=True,
        required_permissions=("view_analytics",),
    )
)


def _get_post_analytics(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "view_analytics")
    if "post_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "post_id is required")
    post, scope = get_post_for_context(args, context, args["post_id"])
    require_perm(context, "view_analytics", scope=scope)
    return wrap_text(build_post_analytics(post).model_dump(mode="json"))


register_tool(
    Tool(
        name="get_post_analytics",
        category="analytics",
        title="Get Post Analytics",
        description=(
            "Read a post's analytics broken down per platform, including latest metric values and "
            "daily since-publish sparklines. Requires the view_analytics permission."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "post_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "Parent Post ID.",
                },
            },
            "required": ["post_id"],
            "additionalProperties": False,
        },
        handler=_get_post_analytics,
        read_only=True,
        idempotent=True,
        required_permissions=("view_analytics",),
    )
)


# ---------------------------------------------------------------------------
# Inbox tools
# ---------------------------------------------------------------------------


_MCP_INBOX_LIMIT_DEFAULT = 50
_MCP_INBOX_LIMIT_MAX = 100


def _list_inbox_messages(args: dict, context: dict[str, Any]) -> dict:
    scopes = filter_scopes_by_perm(args, context, "use_inbox")

    status = args.get("status")
    if status is not None and status not in InboxMessage.Status.values:
        raise JsonRpcError(INVALID_PARAMS, f"status must be one of {', '.join(InboxMessage.Status.values)}")
    message_type = args.get("message_type")
    if message_type is not None and message_type not in InboxMessage.MessageType.values:
        raise JsonRpcError(INVALID_PARAMS, f"message_type must be one of {', '.join(InboxMessage.MessageType.values)}")

    limit, offset = parse_pagination(args, default_limit=_MCP_INBOX_LIMIT_DEFAULT, max_limit=_MCP_INBOX_LIMIT_MAX)

    qs = _visible_inbox_qs_for_scopes(scopes).prefetch_related("replies__author")
    if status:
        qs = qs.filter(status=status)
    if message_type:
        qs = qs.filter(message_type=message_type)
    sa_id = args.get("social_account_id")
    if sa_id is not None:
        sa, scope = resolve_allowed_account(args, context, sa_id)
        require_perm(context, "use_inbox", scope=scope)
        qs = qs.filter(social_account_id=sa.id)
    qs = qs.order_by("-received_at", "id")

    rows = list(qs[offset : offset + limit + 1])
    has_more = len(rows) > limit
    rows = rows[:limit]
    return wrap_text(
        {
            "messages": [_serialize_inbox_message(m) for m in rows],
            "limit": limit,
            "next_cursor": encode_offset_cursor(offset + limit) if has_more else None,
        }
    )


register_tool(
    Tool(
        name="list_inbox_messages",
        category="inbox",
        title="List Inbox Messages",
        description=(
            "List inbound inbox items (comments, mentions, DMs, reviews) across permitted workspaces and "
            "accounts, newest first. Requires the use_inbox permission."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "status": {"type": "string", "enum": list(InboxMessage.Status.values)},
                "message_type": {"type": "string", "enum": list(InboxMessage.MessageType.values)},
                "social_account_id": {"type": "string", "format": "uuid"},
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": _MCP_INBOX_LIMIT_MAX,
                    "default": _MCP_INBOX_LIMIT_DEFAULT,
                },
                "cursor": {"type": "string", "description": "Opaque cursor from a previous call's next_cursor."},
            },
            "additionalProperties": False,
        },
        handler=_list_inbox_messages,
        read_only=True,
        idempotent=True,
        required_permissions=("use_inbox",),
    )
)


def _get_inbox_message(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "use_inbox")
    if "message_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "message_id is required")
    message = _get_inbox_message_for_key(context["api_key"], args["message_id"], args=args, context=context)
    require_perm(context, "use_inbox")
    return wrap_text(_serialize_inbox_message(message))


register_tool(
    Tool(
        name="get_inbox_message",
        category="inbox",
        title="Get Inbox Message",
        description=(
            "Retrieve one inbox message by ID, including its full reply thread and draft replies. "
            "Requires the use_inbox permission."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "message_id": {"type": "string", "format": "uuid"},
            },
            "required": ["message_id"],
            "additionalProperties": False,
        },
        handler=_get_inbox_message,
        read_only=True,
        idempotent=True,
        required_permissions=("use_inbox",),
    )
)


def _create_reply_draft(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "use_inbox")
    if "message_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "message_id is required")
    if not args.get("body"):
        raise JsonRpcError(INVALID_PARAMS, "body is required")
    message = _get_inbox_message_for_key(context["api_key"], args["message_id"], args=args, context=context)
    require_perm(context, "use_inbox")
    try:
        reply = create_reply_draft(
            message=message,
            body=args["body"],
            author=actor_user(context),
        )
    except ValueError as exc:
        raise JsonRpcError(INVALID_PARAMS, str(exc)) from exc
    return wrap_text(_serialize_inbox_reply(reply))


register_tool(
    Tool(
        name="create_reply_draft",
        category="inbox",
        title="Create Reply Draft",
        description=(
            "Draft a reply to an inbox message without sending it. Humans can review it in the inbox or "
            "send later via send_reply. Requires the use_inbox permission."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "message_id": {"type": "string", "format": "uuid"},
                "body": {"type": "string", "minLength": 1, "maxLength": 10000},
            },
            "required": ["message_id", "body"],
            "additionalProperties": False,
        },
        handler=_create_reply_draft,
        required_permissions=("use_inbox",),
    )
)


def _update_reply_draft(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "use_inbox")
    if "reply_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "reply_id is required")
    if not args.get("body"):
        raise JsonRpcError(INVALID_PARAMS, "body is required")
    reply = _get_inbox_reply_for_key(context["api_key"], args["reply_id"], args=args, context=context)
    require_perm(context, "use_inbox")
    try:
        update_reply_draft(reply, body=args["body"])
    except (ReplyStateError, ValueError) as exc:
        raise JsonRpcError(INVALID_PARAMS, str(exc)) from exc
    return wrap_text(_serialize_inbox_reply(reply))


register_tool(
    Tool(
        name="update_reply_draft",
        category="inbox",
        title="Update Reply Draft",
        description="Replace the body of an existing draft (or failed) reply. Requires use_inbox.",
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "reply_id": {"type": "string", "format": "uuid"},
                "body": {"type": "string", "minLength": 1, "maxLength": 10000},
            },
            "required": ["reply_id", "body"],
            "additionalProperties": False,
        },
        handler=_update_reply_draft,
        idempotent=True,
        required_permissions=("use_inbox",),
    )
)


def _discard_reply_draft(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "use_inbox")
    if "reply_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "reply_id is required")
    reply = _get_inbox_reply_for_key(context["api_key"], args["reply_id"], args=args, context=context)
    require_perm(context, "use_inbox")
    reply_id = str(reply.id)
    try:
        discard_reply_draft(reply)
    except ReplyStateError as exc:
        raise JsonRpcError(INVALID_PARAMS, str(exc)) from exc
    return wrap_text({"discarded": True, "reply_id": reply_id})


register_tool(
    Tool(
        name="discard_reply_draft",
        category="inbox",
        title="Discard Reply Draft",
        description="Delete a draft (or failed) reply. Sent replies are permanent. Requires use_inbox.",
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "reply_id": {"type": "string", "format": "uuid"},
            },
            "required": ["reply_id"],
            "additionalProperties": False,
        },
        handler=_discard_reply_draft,
        destructive=True,
        required_permissions=("use_inbox",),
    )
)


def _send_reply(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "reply_from_inbox")
    api_key = context["api_key"]
    actor = actor_user(context)

    if "reply_id" in args and ("message_id" in args or "body" in args):
        raise JsonRpcError(INVALID_PARAMS, "reply_id cannot be combined with message_id or body")
    if "reply_id" in args:
        reply = _get_inbox_reply_for_key(api_key, args["reply_id"], args=args, context=context)
        require_perm(context, "reply_from_inbox")
    else:
        if "message_id" not in args or not args.get("body"):
            raise JsonRpcError(
                INVALID_PARAMS,
                "Provide either reply_id (to send an existing draft) or message_id + body",
            )
        message = _get_inbox_message_for_key(api_key, args["message_id"], args=args, context=context)
        require_perm(context, "reply_from_inbox")
        try:
            reply = create_reply_draft(message=message, body=args["body"], author=actor)
        except ValueError as exc:
            raise JsonRpcError(INVALID_PARAMS, str(exc)) from exc

    try:
        send_reply_now(reply, actor=actor)
    except ReplyStateError as exc:
        raise JsonRpcError(INVALID_PARAMS, str(exc)) from exc
    except Exception as exc:
        raise JsonRpcError(INVALID_PARAMS, f"Reply not sent: {reply.send_error or 'Please try again later.'}") from exc

    return wrap_text(_serialize_inbox_reply(reply))


register_tool(
    Tool(
        name="send_reply",
        category="inbox",
        title="Send Inbox Reply",
        description=(
            "Deliver a reply to an inbox message's platform. Pass `reply_id` to send an existing draft, "
            "or `message_id` + `body` to create and send in one step. Requires reply_from_inbox."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "reply_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "ID of an existing draft/failed reply to send.",
                },
                "message_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "Inbox message to reply to (with `body`) when not using `reply_id`.",
                },
                "body": {"type": "string", "minLength": 1, "maxLength": 10000},
            },
            "oneOf": [
                {
                    "required": ["reply_id"],
                    "not": {"anyOf": [{"required": ["message_id"]}, {"required": ["body"]}]},
                },
                {"required": ["message_id", "body"], "not": {"required": ["reply_id"]}},
            ],
            "additionalProperties": False,
        },
        handler=_send_reply,
        open_world=True,
        required_permissions=("reply_from_inbox",),
    )
)


# Register domain tool packs at import time.
from apps.mcp import (  # noqa: E402, F401
    handlers_boards,
    handlers_composer,
    handlers_footage,
    handlers_ops,
    handlers_workspaces,
)
