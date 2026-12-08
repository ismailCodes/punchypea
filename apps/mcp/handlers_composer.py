"""MCP tools for Ideas & Draft Editing (`apps.composer`)."""

from __future__ import annotations

import contextlib
from typing import Any

from django.db import transaction
from django.db.models import Count, Max, Q
from django.utils import timezone

from apps.api.pagination import encode_offset_cursor
from apps.api.scoping import WorkspaceScope
from apps.boards.models import Board
from apps.boards.serializers import serialize_board_state
from apps.boards.services.templates_catalog import create_board_from_template, seed_board_from_idea
from apps.composer.column_gate import refusal
from apps.composer.models import Idea, IdeaGroup, PlatformPost, Post, PostMedia
from apps.composer.services import media_change_blocker, sync_post_scheduled_at, usable_media_types
from apps.mcp.context import (
    WORKSPACE_TARGET_PROPERTIES,
    activate_scope,
    actor_user,
    get_post_for_context,
    parse_iso_datetime,
    parse_pagination,
    parse_tags_list,
    parse_uuid,
    precheck_perm,
    require_perm,
    resolve_candidates,
    resolve_list_scopes,
    resolve_scope,
    serialize_post,
    visible_media_qs_for_scopes,
    wrap_text,
)
from apps.mcp.protocol import INVALID_PARAMS, JsonRpcError
from apps.mcp.tools import Tool, register_tool

_IDEA_LIMIT_DEFAULT = 50
_IDEA_LIMIT_MAX = 100


def _serialize_idea(idea: Idea, scope: WorkspaceScope, *, include_boards: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": str(idea.id),
        "workspace_id": str(idea.workspace_id),
        "workspace_name": scope.workspace.name,
        "workspace_slug": scope.slug,
        "title": idea.title,
        "description": idea.description,
        "tags": idea.tags or [],
        "group_id": str(idea.group_id) if idea.group_id else None,
        "group": idea.group.name if idea.group else None,
        "position": idea.position,
        "post_id": str(idea.post_id) if idea.post_id else None,
        "created_at": idea.created_at.isoformat(),
        "updated_at": idea.updated_at.isoformat(),
    }
    if include_boards:
        boards = Board.objects.filter(idea=idea, is_archived=False).order_by("-updated_at")
        data["boards"] = [
            {
                "id": str(b.id),
                "title": b.title,
                "template_key": b.template_key,
                "is_subboard": bool(b.parent_board_id),
            }
            for b in boards
        ]
    return data


def _resolve_idea_group(workspace, ref: str) -> IdeaGroup:
    groups = IdeaGroup.objects.filter(workspace=workspace)
    with contextlib.suppress(JsonRpcError):
        found = groups.filter(id=parse_uuid(ref, "group")).first()
        if found is not None:
            return found
    found = groups.filter(name__iexact=ref.strip()).first()
    if found is None:
        raise JsonRpcError(INVALID_PARAMS, f"No idea column {ref!r} in workspace {workspace.name}.")
    return found


def _get_idea_for_context(
    args: dict[str, Any],
    context: dict[str, Any],
    idea_id_str: str,
) -> tuple[Idea, WorkspaceScope]:
    idea_id = parse_uuid(idea_id_str, "idea_id")
    candidates = resolve_candidates(args, context)
    ws_ids = [s.workspace.id for s in candidates]
    try:
        idea = (
            Idea.objects.select_related("group", "workspace", "media_asset")
            .prefetch_related("media_attachments__media_asset")
            .filter(workspace_id__in=ws_ids)
            .get(id=idea_id)
        )
    except Idea.DoesNotExist as exc:
        raise JsonRpcError(INVALID_PARAMS, "Idea not found") from exc
    scope = next(s for s in candidates if s.workspace.id == idea.workspace_id)
    activate_scope(context, scope)
    return idea, scope


# ---------------------------------------------------------------------------
# Ideas CRUD & Conversions
# ---------------------------------------------------------------------------


def _list_idea_groups(args: dict, context: dict[str, Any]) -> dict:
    scopes = resolve_list_scopes(args, context)
    scope_by_ws = {s.workspace.id: s for s in scopes}
    groups = (
        IdeaGroup.objects.filter(workspace_id__in=list(scope_by_ws.keys()))
        .annotate(ideas_count=Count("ideas"))
        .order_by("workspace__name", "position", "created_at")
    )
    return wrap_text(
        {
            "groups": [
                {
                    "id": str(g.id),
                    "workspace_id": str(g.workspace_id),
                    "workspace_name": scope_by_ws[g.workspace_id].workspace.name,
                    "name": g.name,
                    "position": g.position,
                    "ideas": g.ideas_count,
                }
                for g in groups
            ]
        }
    )


register_tool(
    Tool(
        name="list_idea_groups",
        category="ideas",
        title="List Idea Board Columns",
        description="List Kanban columns on the Ideas board across accessible workspaces (including 0-account workspaces).",
        input_schema={
            "type": "object",
            "properties": {**WORKSPACE_TARGET_PROPERTIES},
            "additionalProperties": False,
        },
        handler=_list_idea_groups,
        read_only=True,
        idempotent=True,
    )
)


def _list_ideas(args: dict, context: dict[str, Any]) -> dict:
    scopes = resolve_list_scopes(args, context)
    scope_by_ws = {s.workspace.id: s for s in scopes}
    limit, offset = parse_pagination(args, default_limit=_IDEA_LIMIT_DEFAULT, max_limit=_IDEA_LIMIT_MAX)

    qs = Idea.objects.select_related("group").filter(workspace_id__in=list(scope_by_ws.keys()))
    if args.get("group"):
        ref = str(args["group"]).strip()
        if len(scopes) == 1:
            qs = qs.filter(group=_resolve_idea_group(scopes[0].workspace, ref))
        else:
            try:
                g_uuid = parse_uuid(ref, "group")
                qs = qs.filter(group_id=g_uuid)
            except JsonRpcError:
                qs = qs.filter(group__name__iexact=ref)
    if args.get("tag"):
        qs = qs.filter(tags__contains=[str(args["tag"])])
    if args.get("search"):
        q = str(args["search"]).strip()
        if q:
            qs = qs.filter(Q(title__icontains=q) | Q(description__icontains=q))
    qs = qs.order_by("workspace_id", "group__position", "position", "-created_at", "id")

    rows = list(qs[offset : offset + limit + 1])
    has_more = len(rows) > limit
    rows = rows[:limit]
    return wrap_text(
        {
            "ideas": [_serialize_idea(i, scope_by_ws[i.workspace_id]) for i in rows],
            "limit": limit,
            "next_cursor": encode_offset_cursor(offset + limit) if has_more else None,
        }
    )


register_tool(
    Tool(
        name="list_ideas",
        category="ideas",
        title="List Ideas",
        description="List Idea cards across accessible workspaces with optional column, tag, and keyword filters.",
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "group": {"type": "string", "description": "Filter by Idea column UUID or exact name."},
                "tag": {"type": "string"},
                "search": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": _IDEA_LIMIT_MAX, "default": _IDEA_LIMIT_DEFAULT},
                "cursor": {"type": "string"},
            },
            "additionalProperties": False,
        },
        handler=_list_ideas,
        read_only=True,
        idempotent=True,
    )
)


def _get_idea(args: dict, context: dict[str, Any]) -> dict:
    if "idea_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "idea_id is required")
    idea, scope = _get_idea_for_context(args, context, args["idea_id"])
    return wrap_text(_serialize_idea(idea, scope, include_boards=True))


register_tool(
    Tool(
        name="get_idea",
        category="ideas",
        title="Get Idea",
        description="Retrieve an Idea card by ID, including linked Visual Canvas boards and Composer post ID.",
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "idea_id": {"type": "string", "format": "uuid"},
            },
            "required": ["idea_id"],
            "additionalProperties": False,
        },
        handler=_get_idea,
        read_only=True,
        idempotent=True,
    )
)


def _create_idea(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    scope = resolve_scope(args, context, require_explicit_if_multi=True)
    require_perm(context, "create_posts", scope=scope)
    workspace = scope.workspace

    title = str(args.get("title") or "").strip()
    if not title:
        raise JsonRpcError(INVALID_PARAMS, "title is required")
    description = str(args.get("description") or "")
    tags = parse_tags_list(args)

    group: IdeaGroup | None
    if args.get("group"):
        group = _resolve_idea_group(workspace, str(args["group"]))
    else:
        group = IdeaGroup.objects.filter(workspace=workspace).order_by("position", "created_at").first()

    blocked = refusal(description, workspace.id, group.name if group else "")
    if blocked:
        raise JsonRpcError(INVALID_PARAMS, blocked)

    with transaction.atomic():
        top = Idea.objects.filter(workspace=workspace, group=group).aggregate(m=Max("position"))["m"]
        pos = 0 if top is None else top + 1
        idea = Idea.objects.create(
            workspace=workspace,
            author=actor_user(context),
            title=title[:255],
            description=description,
            tags=tags,
            group=group,
            position=pos,
        )
    return wrap_text(_serialize_idea(idea, scope, include_boards=True))


register_tool(
    Tool(
        name="create_idea",
        category="ideas",
        title="Create Idea",
        description=(
            "Create a new Idea card on a workspace's Ideas Kanban board (honors column readiness gates). "
            "Requires create_posts."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "title": {"type": "string", "minLength": 1, "maxLength": 255},
                "description": {"type": "string", "maxLength": 20000, "default": ""},
                "tags": {"type": "array", "items": {"type": "string"}, "default": []},
                "group": {"type": "string", "description": "Column UUID or name (defaults to first column)."},
            },
            "required": ["title"],
            "additionalProperties": False,
        },
        handler=_create_idea,
        required_permissions=("create_posts",),
    )
)


def _update_idea(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    if "idea_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "idea_id is required")
    idea, scope = _get_idea_for_context(args, context, args["idea_id"])
    require_perm(context, "create_posts", scope=scope)
    workspace = scope.workspace

    with transaction.atomic():
        if "title" in args:
            title = str(args["title"] or "").strip()
            if not title:
                raise JsonRpcError(INVALID_PARAMS, "title cannot be empty")
            idea.title = title[:255]
        if "description" in args:
            idea.description = str(args["description"] or "")
        if "tags" in args:
            idea.tags = parse_tags_list(args)
        if args.get("group"):
            group = _resolve_idea_group(workspace, str(args["group"]))
            if group.id != idea.group_id:
                blocked = refusal(idea.description, workspace.id, group.name)
                if blocked:
                    raise JsonRpcError(INVALID_PARAMS, blocked)
                top = Idea.objects.filter(workspace=workspace, group=group).aggregate(m=Max("position"))["m"]
                idea.group = group
                idea.position = 0 if top is None else top + 1
        elif idea.group is not None and "description" in args:
            blocked = refusal(idea.description, workspace.id, idea.group.name)
            if blocked:
                raise JsonRpcError(INVALID_PARAMS, blocked)
        idea.save()
    return wrap_text(_serialize_idea(idea, scope, include_boards=True))


register_tool(
    Tool(
        name="update_idea",
        category="ideas",
        title="Update / Move Idea",
        description="Edit an Idea's title, markdown description, tags, or move it between Kanban columns.",
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "idea_id": {"type": "string", "format": "uuid"},
                "title": {"type": "string", "minLength": 1, "maxLength": 255},
                "description": {"type": "string", "maxLength": 20000},
                "tags": {"type": "array", "items": {"type": "string"}},
                "group": {"type": "string", "description": "Destination column UUID or name."},
            },
            "required": ["idea_id"],
            "additionalProperties": False,
        },
        handler=_update_idea,
        idempotent=True,
        required_permissions=("create_posts",),
    )
)


def _delete_idea(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    if "idea_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "idea_id is required")
    idea, scope = _get_idea_for_context(args, context, args["idea_id"])
    require_perm(context, "create_posts", scope=scope)
    deleted_id = str(idea.id)
    idea.delete()
    return wrap_text({"deleted": True, "idea_id": deleted_id})


register_tool(
    Tool(
        name="delete_idea",
        category="ideas",
        title="Delete Idea",
        description="Permanently delete an Idea card from the workspace Ideas board. Requires create_posts.",
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "idea_id": {"type": "string", "format": "uuid"},
            },
            "required": ["idea_id"],
            "additionalProperties": False,
        },
        handler=_delete_idea,
        destructive=True,
        required_permissions=("create_posts",),
    )
)


def _idea_to_board(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    if "idea_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "idea_id is required")
    idea, scope = _get_idea_for_context(args, context, args["idea_id"])
    require_perm(context, "create_posts", scope=scope)

    if args.get("force_new", False):
        board = create_board_from_template(
            workspace=scope.workspace,
            user=actor_user(context),
            template_key="youtube_preproduction",
            title=idea.title,
            idea=idea,
        )
        created = True
    else:
        board, created = seed_board_from_idea(workspace=scope.workspace, user=actor_user(context), idea=idea)

    state = serialize_board_state(board)
    state["board"]["workspace_id"] = str(board.workspace_id)
    state["created"] = created
    return wrap_text(state)


register_tool(
    Tool(
        name="idea_to_board",
        category="ideas",
        title="Open Idea as Visual Canvas",
        description=(
            "Convert an Idea card into a Visual Canvas board (or return the already-linked root board). "
            "Requires create_posts."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "idea_id": {"type": "string", "format": "uuid"},
                "force_new": {"type": "boolean", "default": False},
            },
            "required": ["idea_id"],
            "additionalProperties": False,
        },
        handler=_idea_to_board,
        required_permissions=("create_posts",),
    )
)


def _convert_idea_to_post(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    if "idea_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "idea_id is required")
    idea, scope = _get_idea_for_context(args, context, args["idea_id"])
    require_perm(context, "create_posts", scope=scope)

    ordered_media_ids: list[str] = []
    seen: set[str] = set()
    for att in idea.media_attachments.all():
        if att.media_asset_id and str(att.media_asset_id) not in seen:
            seen.add(str(att.media_asset_id))
            ordered_media_ids.append(str(att.media_asset_id))
    if not ordered_media_ids and idea.media_asset_id:
        ordered_media_ids.append(str(idea.media_asset_id))

    tags = [t.strip() for t in (idea.tags or []) if isinstance(t, str) and t.strip()]

    with transaction.atomic():
        post = Post.objects.create(
            workspace=scope.workspace,
            author=actor_user(context),
            title=idea.title or "",
            caption=idea.description or "",
            tags=tags,
        )
        if ordered_media_ids:
            PostMedia.objects.bulk_create(
                [PostMedia(post=post, media_asset_id=aid, position=idx) for idx, aid in enumerate(ordered_media_ids)]
            )
        if scope.allowlisted_accounts:
            PlatformPost.objects.bulk_create(
                [PlatformPost(post=post, social_account=acc) for acc in scope.allowlisted_accounts]
            )
        if not idea.post_id:
            idea.post = post
            idea.save(update_fields=["post", "updated_at"])

    post = Post.objects.prefetch_related("platform_posts__social_account", "media_attachments__media_asset").get(
        id=post.id
    )
    return wrap_text({"idea_id": str(idea.id), "post": serialize_post(post, scope)})


register_tool(
    Tool(
        name="convert_idea_to_post",
        category="ideas",
        title="Convert Idea to Composer Draft",
        description=(
            "Promote an Idea card (title, markdown copy, tags, and attached media) into a Composer draft Post "
            "scoped strictly to allowlisted accounts. Requires create_posts."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "idea_id": {"type": "string", "format": "uuid"},
            },
            "required": ["idea_id"],
            "additionalProperties": False,
        },
        handler=_convert_idea_to_post,
        required_permissions=("create_posts",),
    )
)


# ---------------------------------------------------------------------------
# Draft / Editable Post Updates
# ---------------------------------------------------------------------------


def _update_draft(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    if "post_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "post_id is required")
    post, scope = get_post_for_context(args, context, args["post_id"])
    require_perm(context, "create_posts", scope=scope)

    if not post.is_editable:
        raise JsonRpcError(INVALID_PARAMS, f"Post is not editable in status {post.status}.")

    if "scheduled_at" in args and args["scheduled_at"] is not None:
        if post.platform_posts.filter(status="scheduled").exists():
            require_perm(context, "publish_directly", scope=scope)
        new_scheduled_at = parse_iso_datetime(args["scheduled_at"], "scheduled_at")
    else:
        new_scheduled_at = None

    has_proposed = "proposed_publish_at" in args
    new_proposed = None
    if has_proposed and args["proposed_publish_at"] is not None:
        new_proposed = parse_iso_datetime(args["proposed_publish_at"], "proposed_publish_at")

    wanted_media: list = []
    resolved_assets: dict = {}
    has_media = "media_asset_ids" in args and args["media_asset_ids"] is not None
    if has_media:
        wanted_media = [parse_uuid(mid, "media_asset_ids[]") for mid in args["media_asset_ids"]]
        resolved_assets = {a.id: a for a in visible_media_qs_for_scopes([scope]).filter(id__in=wanted_media)}
        missing = [str(i) for i in wanted_media if i not in resolved_assets]
        if missing:
            raise JsonRpcError(INVALID_PARAMS, f"Media asset(s) not accessible in this workspace: {missing}")
        reason = media_change_blocker(
            post,
            media_types_after=usable_media_types(resolved_assets[mid] for mid in wanted_media),
        )
        if reason:
            raise JsonRpcError(INVALID_PARAMS, reason)

    tags = parse_tags_list(args) if "tags" in args else None

    with transaction.atomic():
        update_fields: list[str] = []
        if "caption" in args and args["caption"] is not None:
            post.caption = str(args["caption"])
            update_fields.append("caption")
        if "title" in args and args["title"] is not None:
            post.title = str(args["title"])[:255]
            update_fields.append("title")
        if "first_comment" in args and args["first_comment"] is not None:
            post.first_comment = str(args["first_comment"])
            update_fields.append("first_comment")
        if "internal_notes" in args and args["internal_notes"] is not None:
            post.internal_notes = str(args["internal_notes"])
            update_fields.append("internal_notes")
        if tags is not None:
            post.tags = tags
            update_fields.append("tags")
        if new_scheduled_at is not None:
            post.platform_posts.filter(status="scheduled").update(
                scheduled_at=new_scheduled_at,
                updated_at=timezone.now(),
            )
            post.scheduled_at = new_scheduled_at
            update_fields.append("scheduled_at")
        if has_proposed:
            post.proposed_publish_at = new_proposed
            update_fields.append("proposed_publish_at")
        if has_media:
            post.media_attachments.all().delete()
            for position, mid in enumerate(wanted_media):
                PostMedia.objects.create(
                    post=post,
                    media_asset=resolved_assets[mid],
                    position=position,
                )

        if update_fields:
            post.save(update_fields=[*update_fields, "updated_at"])
        sync_post_scheduled_at(post)

    post.refresh_from_db()
    post = Post.objects.prefetch_related("platform_posts__social_account", "media_attachments__media_asset").get(
        id=post.id
    )
    return wrap_text(serialize_post(post, scope))


register_tool(
    Tool(
        name="update_draft",
        category="publishing",
        title="Edit Draft / Editable Post",
        description=(
            "Update caption, title, first_comment, internal_notes, tags, media_asset_ids, or proposed_publish_at "
            "on an editable post (mirrors PATCH /api/v1/posts/{post_id}). Re-timing a scheduled post also requires "
            "publish_directly."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "post_id": {"type": "string", "format": "uuid"},
                "caption": {"type": "string", "maxLength": 10000},
                "title": {"type": "string", "maxLength": 255},
                "first_comment": {"type": "string", "maxLength": 5000},
                "internal_notes": {"type": "string", "maxLength": 10000},
                "tags": {"type": "array", "items": {"type": "string"}},
                "media_asset_ids": {"type": "array", "items": {"type": "string", "format": "uuid"}},
                "proposed_publish_at": {"type": ["string", "null"]},
                "scheduled_at": {"type": ["string", "null"]},
            },
            "required": ["post_id"],
            "additionalProperties": False,
        },
        handler=_update_draft,
        idempotent=True,
        required_permissions=("create_posts",),
    )
)
