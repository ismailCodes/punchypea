"""MCP tools for Visual Canvas (Boards) & Shot Inspiration Clipper (`apps.boards`)."""

from __future__ import annotations

import contextlib
from typing import Any

from django.db import transaction
from django.db.models import Count, Max

from apps.api.pagination import encode_offset_cursor
from apps.api.scoping import WorkspaceScope
from apps.boards.models import Board, BoardEdge, BoardItem
from apps.boards.providers import get_provider, list_providers, search_provider
from apps.boards.serializers import (
    normalize_swatch_payload,
    serialize_board_state,
    serialize_board_summary,
    serialize_edge,
    serialize_item,
    serialize_shot_inspiration,
)
from apps.boards.services.shot_clipper import ShotClipError, clip_shot_to_workspace
from apps.boards.services.templates_catalog import (
    create_board_from_template,
    list_board_templates,
    promote_board_to_post,
)
from apps.common.validators import is_valid_hex_color
from apps.composer.column_gate import refusal
from apps.composer.models import Idea, IdeaGroup
from apps.mcp.context import (
    WORKSPACE_TARGET_PROPERTIES,
    activate_scope,
    actor_user,
    parse_pagination,
    parse_tags_list,
    parse_uuid,
    precheck_perm,
    render_board_markdown,
    require_perm,
    resolve_candidates,
    resolve_list_scopes,
    resolve_scope,
    serialize_post,
    wrap_text,
)
from apps.mcp.protocol import INVALID_PARAMS, JsonRpcError
from apps.mcp.tools import Tool, register_tool
from apps.media_library.models import MediaAsset

_BOARD_LIMIT_DEFAULT = 25
_BOARD_LIMIT_MAX = 100


def _reindex_column_items(column_item: BoardItem) -> None:
    for idx, child in enumerate(column_item.column_items.order_by("position", "created_at")):
        if child.position != idx:
            child.position = idx
            child.save(update_fields=["position", "updated_at"])


def _get_board_for_context(
    args: dict[str, Any],
    context: dict[str, Any],
    board_id_str: str,
) -> tuple[Board, WorkspaceScope]:
    board_id = parse_uuid(board_id_str, "board_id")
    candidates = resolve_candidates(args, context)
    ws_ids = [s.workspace.id for s in candidates]
    try:
        board = (
            Board.objects.select_related("workspace", "workspace__organization", "parent_board", "idea")
            .filter(workspace_id__in=ws_ids, is_archived=False)
            .get(id=board_id)
        )
    except Board.DoesNotExist as exc:
        raise JsonRpcError(INVALID_PARAMS, "Board not found") from exc
    scope = next(s for s in candidates if s.workspace.id == board.workspace_id)
    activate_scope(context, scope)
    return board, scope


# ---------------------------------------------------------------------------
# Board read & lifecycle tools
# ---------------------------------------------------------------------------


def _list_board_templates(args: dict, context: dict[str, Any]) -> dict:
    return wrap_text({"templates": list_board_templates()})


register_tool(
    Tool(
        name="list_board_templates",
        category="boards",
        title="List Canvas Templates",
        description="Return available Visual Canvas starter templates (e.g. youtube_preproduction, moodboard, blank).",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        handler=_list_board_templates,
        read_only=True,
        idempotent=True,
    )
)


def _list_boards(args: dict, context: dict[str, Any]) -> dict:
    scopes = resolve_list_scopes(args, context)
    scope_by_ws = {s.workspace.id: s for s in scopes}
    limit, offset = parse_pagination(args, default_limit=_BOARD_LIMIT_DEFAULT, max_limit=_BOARD_LIMIT_MAX)

    qs = (
        Board.objects.select_related("workspace", "parent_board", "idea")
        .annotate(item_count=Count("items", distinct=True), subboard_count=Count("subboards", distinct=True))
        .filter(workspace_id__in=list(scope_by_ws.keys()), is_archived=False)
    )
    if not args.get("include_subboards", False):
        qs = qs.filter(parent_board__isnull=True)
    if args.get("idea_id"):
        qs = qs.filter(idea_id=parse_uuid(args["idea_id"], "idea_id"))
    if args.get("template_key"):
        qs = qs.filter(template_key=str(args["template_key"]).strip())
    qs = qs.order_by("-updated_at", "id")

    rows = list(qs[offset : offset + limit + 1])
    has_more = len(rows) > limit
    rows = rows[:limit]
    items = []
    for b in rows:
        s = scope_by_ws[b.workspace_id]
        summary = serialize_board_summary(b)
        summary["workspace_name"] = s.workspace.name
        summary["workspace_slug"] = s.slug
        summary["item_count"] = b.item_count
        summary["subboard_count"] = b.subboard_count
        items.append(summary)
    return wrap_text(
        {
            "boards": items,
            "limit": limit,
            "next_cursor": encode_offset_cursor(offset + limit) if has_more else None,
        }
    )


register_tool(
    Tool(
        name="list_boards",
        category="boards",
        title="List Visual Canvas Boards",
        description=(
            "List active Visual Canvas boards across accessible workspaces (or narrow via "
            "workspace_id / workspace_slug). Works even when workspaces have 0 social accounts."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "include_subboards": {"type": "boolean", "default": False},
                "idea_id": {"type": "string", "format": "uuid"},
                "template_key": {"type": "string"},
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": _BOARD_LIMIT_MAX,
                    "default": _BOARD_LIMIT_DEFAULT,
                },
                "cursor": {"type": "string"},
            },
            "additionalProperties": False,
        },
        handler=_list_boards,
        read_only=True,
        idempotent=True,
        example_prompt="List all root Visual Canvas boards across my workspaces.",
    )
)


def _get_board(args: dict, context: dict[str, Any]) -> dict:
    if "board_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "board_id is required")
    fmt = args.get("format", "json")
    if fmt not in ("json", "markdown", "both"):
        raise JsonRpcError(INVALID_PARAMS, "format must be json, markdown, or both")
    board, _scope = _get_board_for_context(args, context, args["board_id"])
    payload: dict[str, Any] = {}
    if fmt in ("json", "both"):
        payload.update(serialize_board_state(board))
    else:
        payload["board"] = serialize_board_summary(board)
    payload["board"]["workspace_id"] = str(board.workspace_id)
    if fmt in ("markdown", "both"):
        payload["markdown"] = render_board_markdown(board)
    return wrap_text(payload)


register_tool(
    Tool(
        name="get_board",
        category="boards",
        title="Get Visual Canvas Board",
        description=(
            "Retrieve a Visual Canvas board including all cards, columns, unsorted tray items, "
            "SVG connectors, sub-boards, and optional clean Markdown synthesis."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "board_id": {"type": "string", "format": "uuid"},
                "format": {"type": "string", "enum": ["json", "markdown", "both"], "default": "json"},
            },
            "required": ["board_id"],
            "additionalProperties": False,
        },
        handler=_get_board,
        read_only=True,
        idempotent=True,
    )
)


def _create_board(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    scope = resolve_scope(args, context, require_explicit_if_multi=True)
    require_perm(context, "create_posts", scope=scope)
    workspace = scope.workspace

    valid_templates = {t["key"] for t in list_board_templates()}
    template_key = str(args.get("template_key") or "blank").strip()
    if template_key not in valid_templates:
        raise JsonRpcError(INVALID_PARAMS, f"Unsupported template_key; choose from {sorted(valid_templates)}")

    parent_board = None
    if args.get("parent_board_id"):
        parent_id = parse_uuid(args["parent_board_id"], "parent_board_id")
        parent_board = Board.objects.filter(id=parent_id, workspace=workspace, is_archived=False).first()
        if parent_board is None:
            raise JsonRpcError(INVALID_PARAMS, "parent_board_id not found in this workspace")

    idea = None
    if args.get("idea_id"):
        idea_id = parse_uuid(args["idea_id"], "idea_id")
        idea = Idea.objects.filter(id=idea_id, workspace=workspace).first()
        if idea is None:
            raise JsonRpcError(INVALID_PARAMS, "idea_id not found in this workspace")

    title = str(args.get("title") or "").strip()[:255]
    board = create_board_from_template(
        workspace=workspace,
        user=actor_user(context),
        template_key=template_key,
        title=title,
        parent_board=parent_board,
        idea=idea,
    )
    if args.get("description"):
        board.description = str(args["description"])
        board.save(update_fields=["description", "updated_at"])
    state = serialize_board_state(board)
    state["board"]["workspace_id"] = str(board.workspace_id)
    return wrap_text(state)


register_tool(
    Tool(
        name="create_board",
        category="boards",
        title="Create Visual Canvas Board",
        description=(
            "Create a new Visual Canvas board from a template ('youtube_preproduction', 'moodboard', 'blank'). "
            "Multi-workspace keys must specify workspace_id or workspace_slug. Requires create_posts."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "title": {"type": "string", "maxLength": 255},
                "description": {"type": "string", "maxLength": 5000},
                "template_key": {
                    "type": "string",
                    "enum": ["youtube_preproduction", "moodboard", "blank"],
                    "default": "blank",
                },
                "parent_board_id": {"type": "string", "format": "uuid"},
                "idea_id": {"type": "string", "format": "uuid"},
            },
            "additionalProperties": False,
        },
        handler=_create_board,
        required_permissions=("create_posts",),
        example_prompt="Create a youtube_preproduction Visual Canvas board titled 'Behind the Studio Build'.",
    )
)


def _update_board(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    if "board_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "board_id is required")
    board, scope = _get_board_for_context(args, context, args["board_id"])
    require_perm(context, "create_posts", scope=scope)

    updated_fields: list[str] = []
    if "title" in args:
        title = str(args["title"] or "").strip()
        if not title:
            raise JsonRpcError(INVALID_PARAMS, "title cannot be empty")
        board.title = title[:255]
        updated_fields.append("title")
    if "description" in args:
        board.description = str(args["description"] or "")
        updated_fields.append("description")
    if "viewport" in args:
        vp = args["viewport"]
        if not isinstance(vp, dict):
            raise JsonRpcError(INVALID_PARAMS, "viewport must be an object")
        try:
            zoom = max(0.35, min(2.0, float(vp.get("zoom", 1.0))))
            vx = float(vp.get("x", 0.0))
            vy = float(vp.get("y", 0.0))
        except (TypeError, ValueError) as exc:
            raise JsonRpcError(INVALID_PARAMS, "viewport coordinates must be numeric") from exc
        board.viewport_json = {"x": vx, "y": vy, "zoom": zoom}
        updated_fields.append("viewport_json")
    if "idea_id" in args:
        raw_idea = args["idea_id"]
        if raw_idea in (None, ""):
            board.idea = None
        else:
            idea_uuid = parse_uuid(raw_idea, "idea_id")
            idea = Idea.objects.filter(id=idea_uuid, workspace=board.workspace).first()
            if idea is None:
                raise JsonRpcError(INVALID_PARAMS, "idea_id not found in this workspace")
            board.idea = idea
        updated_fields.append("idea")

    if updated_fields:
        updated_fields.append("updated_at")
        board.save(update_fields=updated_fields)
    summary = serialize_board_state(board)["board"]
    summary["workspace_id"] = str(board.workspace_id)
    return wrap_text({"board": summary})


register_tool(
    Tool(
        name="update_board",
        category="boards",
        title="Update Visual Canvas Board",
        description="Update a board's title, description, viewport, or linked Idea. Requires create_posts.",
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "board_id": {"type": "string", "format": "uuid"},
                "title": {"type": "string", "minLength": 1, "maxLength": 255},
                "description": {"type": "string", "maxLength": 5000},
                "viewport": {
                    "type": "object",
                    "properties": {
                        "x": {"type": "number"},
                        "y": {"type": "number"},
                        "zoom": {"type": "number"},
                    },
                    "additionalProperties": False,
                },
                "idea_id": {"type": ["string", "null"], "description": "Idea UUID to link, or null to unlink."},
            },
            "required": ["board_id"],
            "additionalProperties": False,
        },
        handler=_update_board,
        idempotent=True,
        required_permissions=("create_posts",),
    )
)


def _delete_board(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    if "board_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "board_id is required")
    board, scope = _get_board_for_context(args, context, args["board_id"])
    require_perm(context, "create_posts", scope=scope)
    board_id = str(board.id)
    board.is_archived = True
    board.save(update_fields=["is_archived", "updated_at"])
    return wrap_text({"deleted": True, "archived": True, "board_id": board_id})


register_tool(
    Tool(
        name="delete_board",
        category="boards",
        title="Archive Board",
        description="Archive (soft-delete) a Visual Canvas board. Requires create_posts.",
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "board_id": {"type": "string", "format": "uuid"},
            },
            "required": ["board_id"],
            "additionalProperties": False,
        },
        handler=_delete_board,
        destructive=True,
        required_permissions=("create_posts",),
    )
)


# ---------------------------------------------------------------------------
# Board items & connectors
# ---------------------------------------------------------------------------


def _create_board_item(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    if "board_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "board_id is required")
    kind = args.get("kind")
    if kind not in BoardItem.Kind.values:
        raise JsonRpcError(INVALID_PARAMS, f"kind must be one of {list(BoardItem.Kind.values)}")

    board, scope = _get_board_for_context(args, context, args["board_id"])
    require_perm(context, "create_posts", scope=scope)
    workspace = scope.workspace

    color = str(args.get("color") or "").strip()
    if color and not is_valid_hex_color(color):
        raise JsonRpcError(INVALID_PARAMS, "color must be a 6-digit hex code like #4F46E5")

    parent_col = None
    if args.get("parent_column_id"):
        col_uuid = parse_uuid(args["parent_column_id"], "parent_column_id")
        parent_col = board.items.filter(id=col_uuid, kind=BoardItem.Kind.COLUMN).first()
        if parent_col is None:
            raise JsonRpcError(INVALID_PARAMS, "parent_column_id not found on this board")
        if kind == BoardItem.Kind.COLUMN:
            raise JsonRpcError(INVALID_PARAMS, "Columns cannot be nested inside columns")

    media_asset = None
    if args.get("media_asset_id"):
        ma_uuid = parse_uuid(args["media_asset_id"], "media_asset_id")
        media_asset = (
            MediaAsset.objects.for_workspace_with_shared(
                workspace_id=workspace.id,
                organization_id=workspace.organization_id,
            )
            .filter(id=ma_uuid)
            .first()
        )
        if media_asset is None:
            raise JsonRpcError(INVALID_PARAMS, "media_asset_id not found in this workspace")

    payload = args.get("payload") if args.get("payload") is not None else {}
    if not isinstance(payload, dict):
        raise JsonRpcError(INVALID_PARAMS, "payload must be an object")
    if kind == BoardItem.Kind.SWATCH:
        try:
            payload = normalize_swatch_payload(payload)
        except ValueError as exc:
            raise JsonRpcError(INVALID_PARAMS, str(exc)) from exc

    default_widths = {
        BoardItem.Kind.COLUMN: 300.0,
        BoardItem.Kind.SHOT_REF: 300.0,
        BoardItem.Kind.SWATCH: 280.0,
        BoardItem.Kind.SUBBOARD: 260.0,
    }
    default_heights = {
        BoardItem.Kind.COLUMN: 420.0,
        BoardItem.Kind.SHOT_REF: 300.0,
        BoardItem.Kind.SWATCH: 220.0,
        BoardItem.Kind.SUBBOARD: 110.0,
    }
    title = str(args.get("title") or "").strip()[:255]
    default_titles = {
        BoardItem.Kind.COLUMN: "New Column",
        BoardItem.Kind.SUBBOARD: "New Sub-Board",
        BoardItem.Kind.CHECKLIST: "Checklist",
        BoardItem.Kind.SWATCH: "Color Swatch",
    }
    if not title:
        title = default_titles.get(kind, "")

    is_unsorted = bool(args.get("is_unsorted", False))
    if is_unsorted:
        parent_col = None

    with transaction.atomic():
        target_board = None
        if kind == BoardItem.Kind.SUBBOARD:
            if args.get("target_board_id"):
                tb_uuid = parse_uuid(args["target_board_id"], "target_board_id")
                target_board = Board.objects.filter(id=tb_uuid, workspace=workspace, is_archived=False).first()
                if target_board is None:
                    raise JsonRpcError(INVALID_PARAMS, "target_board_id not found in this workspace")
            else:
                target_board = create_board_from_template(
                    workspace=workspace,
                    user=actor_user(context),
                    template_key="blank",
                    title=title,
                    parent_board=board,
                )

        pos = 0
        if parent_col is not None:
            max_pos = parent_col.column_items.aggregate(m=Max("position"))["m"]
            pos = (max_pos + 1) if max_pos is not None else 0

        max_z = board.items.aggregate(m=Max("z_index"))["m"] or 1
        item = BoardItem.objects.create(
            board=board,
            kind=kind,
            parent_column=parent_col,
            target_board=target_board,
            media_asset=media_asset,
            title=title,
            position=pos,
            x=float(args.get("x", 120.0)),
            y=float(args.get("y", 120.0)),
            width=max(180.0, min(900.0, float(args.get("width", default_widths.get(kind, 280.0))))),
            height=max(80.0, min(1400.0, float(args.get("height", default_heights.get(kind, 180.0))))),
            z_index=max_z + 1,
            color=color,
            is_unsorted=is_unsorted,
            payload_json=payload,
        )

    sub_counts = {str(target_board.id): target_board.items.count()} if target_board else None
    return wrap_text({"item": serialize_item(item, subboard_counts=sub_counts)})


register_tool(
    Tool(
        name="create_board_item",
        category="boards",
        title="Add Canvas Card / Column",
        description=(
            "Create a card, column, checklist, shot reference, color swatch, link, or sub-board portal "
            "on a Visual Canvas board. Requires create_posts."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "board_id": {"type": "string", "format": "uuid"},
                "kind": {"type": "string", "enum": list(BoardItem.Kind.values)},
                "title": {"type": "string", "maxLength": 255},
                "payload": {
                    "type": "object",
                    "description": "Structured content: {body, variant} for note, {items: [{text, done}]} for checklist, {colors} for swatch, {url} for link.",
                },
                "x": {"type": "number", "default": 120.0},
                "y": {"type": "number", "default": 120.0},
                "width": {"type": "number", "minimum": 180, "maximum": 900},
                "height": {"type": "number", "minimum": 80, "maximum": 1400},
                "color": {"type": "string", "description": "Optional 6-digit hex color like #4F46E5."},
                "parent_column_id": {"type": "string", "format": "uuid"},
                "target_board_id": {"type": "string", "format": "uuid"},
                "media_asset_id": {"type": "string", "format": "uuid"},
                "is_unsorted": {"type": "boolean", "default": False},
            },
            "required": ["board_id", "kind"],
            "additionalProperties": False,
        },
        handler=_create_board_item,
        required_permissions=("create_posts",),
    )
)


def _update_board_item(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    if "board_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "board_id is required")
    if "item_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "item_id is required")
    board, scope = _get_board_for_context(args, context, args["board_id"])
    require_perm(context, "create_posts", scope=scope)
    item_uuid = parse_uuid(args["item_id"], "item_id")
    item = board.items.select_related("parent_column", "target_board", "media_asset").filter(id=item_uuid).first()
    if item is None:
        raise JsonRpcError(INVALID_PARAMS, "Board item not found")

    old_col = item.parent_column
    new_col = old_col

    if "title" in args:
        item.title = str(args["title"] or "").strip()[:255]
    if "color" in args:
        col_val = str(args["color"] or "").strip()
        if col_val and not is_valid_hex_color(col_val):
            raise JsonRpcError(INVALID_PARAMS, "Invalid hex color")
        item.color = col_val
    for num_field in ("x", "y", "width", "height"):
        if num_field in args:
            val = float(args[num_field])
            if num_field == "width":
                val = max(180.0, min(900.0, val))
            if num_field == "height":
                val = max(80.0, min(1400.0, val))
            setattr(item, num_field, val)
    if "z_index" in args:
        with contextlib.suppress(TypeError, ValueError):
            item.z_index = int(args["z_index"])
    if "payload" in args:
        if not isinstance(args["payload"], dict):
            raise JsonRpcError(INVALID_PARAMS, "payload must be an object")
        next_payload = args["payload"]
        if item.kind == BoardItem.Kind.SWATCH:
            try:
                next_payload = normalize_swatch_payload(next_payload)
            except ValueError as exc:
                raise JsonRpcError(INVALID_PARAMS, str(exc)) from exc
        item.payload_json = next_payload
    if "is_unsorted" in args:
        item.is_unsorted = bool(args["is_unsorted"])
        if item.is_unsorted:
            new_col = None
    if "parent_column_id" in args:
        raw_col = args["parent_column_id"]
        if raw_col in (None, ""):
            new_col = None
        else:
            if item.kind == BoardItem.Kind.COLUMN:
                raise JsonRpcError(INVALID_PARAMS, "Columns cannot be placed inside other columns")
            col_uuid = parse_uuid(raw_col, "parent_column_id")
            new_col = board.items.filter(id=col_uuid, kind=BoardItem.Kind.COLUMN).first()
            if new_col is None:
                raise JsonRpcError(INVALID_PARAMS, "Target column not found on this board")
            item.is_unsorted = False

    with transaction.atomic():
        item.parent_column = new_col
        if "position" in args:
            item.position = max(0, int(args["position"]))
        elif new_col and new_col != old_col:
            max_pos = new_col.column_items.exclude(id=item.id).aggregate(m=Max("position"))["m"]
            item.position = (max_pos + 1) if max_pos is not None else 0
        item.save()

        if new_col and "position" in args:
            siblings = list(new_col.column_items.exclude(id=item.id).order_by("position", "created_at"))
            siblings.insert(min(item.position, len(siblings)), item)
            for idx, child in enumerate(siblings):
                if child.position != idx:
                    child.position = idx
                    child.save(update_fields=["position", "updated_at"])
        if old_col and old_col != new_col:
            _reindex_column_items(old_col)

    sub_counts = {str(item.target_board.id): item.target_board.items.count()} if item.target_board is not None else None
    return wrap_text({"item": serialize_item(item, subboard_counts=sub_counts)})


register_tool(
    Tool(
        name="update_board_item",
        category="boards",
        title="Update / Move Canvas Item",
        description=(
            "Edit a card or column on a Visual Canvas board: update title, payload, color, position/size, "
            "or move inside/out of a column or unsorted tray. Requires create_posts."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "board_id": {"type": "string", "format": "uuid"},
                "item_id": {"type": "string", "format": "uuid"},
                "title": {"type": "string", "maxLength": 255},
                "color": {"type": "string"},
                "x": {"type": "number"},
                "y": {"type": "number"},
                "width": {"type": "number", "minimum": 180, "maximum": 900},
                "height": {"type": "number", "minimum": 80, "maximum": 1400},
                "z_index": {"type": "integer"},
                "payload": {"type": "object"},
                "parent_column_id": {"type": ["string", "null"]},
                "position": {"type": "integer", "minimum": 0},
                "is_unsorted": {"type": "boolean"},
            },
            "required": ["board_id", "item_id"],
            "additionalProperties": False,
        },
        handler=_update_board_item,
        idempotent=True,
        required_permissions=("create_posts",),
    )
)


def _delete_board_item(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    if "board_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "board_id is required")
    if "item_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "item_id is required")
    board, scope = _get_board_for_context(args, context, args["board_id"])
    require_perm(context, "create_posts", scope=scope)
    item_uuid = parse_uuid(args["item_id"], "item_id")
    item = board.items.select_related("parent_column").filter(id=item_uuid).first()
    if item is None:
        raise JsonRpcError(INVALID_PARAMS, "Board item not found")

    old_col = item.parent_column
    deleted_id = str(item.id)
    with transaction.atomic():
        if item.kind == BoardItem.Kind.COLUMN:
            for idx, child in enumerate(item.column_items.order_by("position", "created_at")):
                child.parent_column = None
                child.x = item.x + 12
                child.y = item.y + 64 + idx * 140
                child.save(update_fields=["parent_column", "x", "y", "updated_at"])
        item.delete()
        if old_col:
            _reindex_column_items(old_col)
    return wrap_text({"deleted": True, "item_id": deleted_id})


register_tool(
    Tool(
        name="delete_board_item",
        category="boards",
        title="Delete Canvas Item",
        description=(
            "Delete a card or column from a Visual Canvas board (deleting a column safely detaches its child "
            "cards onto the canvas). Requires create_posts."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "board_id": {"type": "string", "format": "uuid"},
                "item_id": {"type": "string", "format": "uuid"},
            },
            "required": ["board_id", "item_id"],
            "additionalProperties": False,
        },
        handler=_delete_board_item,
        destructive=True,
        required_permissions=("create_posts",),
    )
)


def _create_board_edge(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    if "board_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "board_id is required")
    if "from_item_id" not in args or "to_item_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "from_item_id and to_item_id are required")
    board, scope = _get_board_for_context(args, context, args["board_id"])
    require_perm(context, "create_posts", scope=scope)

    from_uuid = parse_uuid(args["from_item_id"], "from_item_id")
    to_uuid = parse_uuid(args["to_item_id"], "to_item_id")
    if from_uuid == to_uuid:
        raise JsonRpcError(INVALID_PARAMS, "from_item_id and to_item_id must be distinct items")

    from_item = board.items.filter(id=from_uuid).first()
    to_item = board.items.filter(id=to_uuid).first()
    if from_item is None or to_item is None:
        raise JsonRpcError(INVALID_PARAMS, "Both items must belong to this board")

    style = str(args.get("style") or BoardEdge.Style.CURVED).strip()
    if style not in BoardEdge.Style.values:
        raise JsonRpcError(INVALID_PARAMS, f"style must be one of {list(BoardEdge.Style.values)}")
    color = str(args.get("color") or "#4F46E5").strip()
    if color and not is_valid_hex_color(color):
        raise JsonRpcError(INVALID_PARAMS, "Invalid edge hex color")

    edge = BoardEdge.objects.create(
        board=board,
        from_item=from_item,
        to_item=to_item,
        label=str(args.get("label") or "").strip()[:120],
        style=style,
        color=color or "#4F46E5",
    )
    return wrap_text({"edge": serialize_edge(edge)})


register_tool(
    Tool(
        name="create_board_edge",
        category="boards",
        title="Connect Canvas Items",
        description="Draw a visual SVG flow connector arrow between two items on a board. Requires create_posts.",
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "board_id": {"type": "string", "format": "uuid"},
                "from_item_id": {"type": "string", "format": "uuid"},
                "to_item_id": {"type": "string", "format": "uuid"},
                "label": {"type": "string", "maxLength": 120},
                "style": {"type": "string", "enum": list(BoardEdge.Style.values), "default": "curved"},
                "color": {"type": "string", "default": "#4F46E5"},
            },
            "required": ["board_id", "from_item_id", "to_item_id"],
            "additionalProperties": False,
        },
        handler=_create_board_edge,
        required_permissions=("create_posts",),
    )
)


def _delete_board_edge(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    if "board_id" not in args or "edge_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "board_id and edge_id are required")
    board, scope = _get_board_for_context(args, context, args["board_id"])
    require_perm(context, "create_posts", scope=scope)
    edge_uuid = parse_uuid(args["edge_id"], "edge_id")
    edge = board.edges.filter(id=edge_uuid).first()
    if edge is None:
        raise JsonRpcError(INVALID_PARAMS, "Board connector edge not found")
    edge_id = str(edge.id)
    edge.delete()
    return wrap_text({"deleted": True, "edge_id": edge_id})


register_tool(
    Tool(
        name="delete_board_edge",
        category="boards",
        title="Remove Canvas Connector",
        description="Delete an SVG flow connector from a board. Requires create_posts.",
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "board_id": {"type": "string", "format": "uuid"},
                "edge_id": {"type": "string", "format": "uuid"},
            },
            "required": ["board_id", "edge_id"],
            "additionalProperties": False,
        },
        handler=_delete_board_edge,
        destructive=True,
        required_permissions=("create_posts",),
    )
)


def _board_to_idea(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    if "board_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "board_id is required")
    board, scope = _get_board_for_context(args, context, args["board_id"])
    require_perm(context, "create_posts", scope=scope)
    workspace = scope.workspace

    group = None
    if args.get("group"):
        ref = str(args["group"]).strip()
        groups = IdeaGroup.objects.filter(workspace=workspace)
        with contextlib.suppress(JsonRpcError):
            group = groups.filter(id=parse_uuid(ref, "group")).first()
        if group is None:
            group = groups.filter(name__iexact=ref).first()
        if group is None:
            raise JsonRpcError(INVALID_PARAMS, f"No idea column {ref!r} in this workspace")
    elif board.idea and board.idea.group_id:
        group = board.idea.group
    else:
        group = IdeaGroup.objects.filter(workspace=workspace).order_by("position", "created_at").first()

    title = str(args.get("title") or board.title).strip()[:255] or "Canvas Concept"
    description = render_board_markdown(board)
    tags = parse_tags_list(args) if "tags" in args else (board.idea.tags if board.idea else [])

    blocked = refusal(description, workspace.id, group.name if group else "")
    if blocked:
        raise JsonRpcError(INVALID_PARAMS, blocked)

    with transaction.atomic():
        if board.idea and not args.get("create_new", False):
            idea = board.idea
            idea.title = title
            idea.description = description
            if "tags" in args:
                idea.tags = tags
            if group is not None and group.id != idea.group_id:
                idea.group = group
            idea.save()
        else:
            top = Idea.objects.filter(workspace=workspace, group=group).aggregate(m=Max("position"))["m"]
            pos = 0 if top is None else top + 1
            idea = Idea.objects.create(
                workspace=workspace,
                author=actor_user(context),
                title=title,
                description=description,
                tags=tags,
                group=group,
                position=pos,
            )
            if not board.idea_id:
                board.idea = idea
                board.save(update_fields=["idea", "updated_at"])

    return wrap_text(
        {
            "board_id": str(board.id),
            "idea": {
                "id": str(idea.id),
                "workspace_id": str(idea.workspace_id),
                "title": idea.title,
                "description": idea.description,
                "tags": idea.tags or [],
                "group_id": str(idea.group_id) if idea.group_id else None,
                "group": idea.group.name if idea.group else None,
            },
        }
    )


register_tool(
    Tool(
        name="board_to_idea",
        category="boards",
        title="Sync Board to Composer Idea",
        description=(
            "Export a Visual Canvas board into a structured Markdown Composer Idea (updating the linked "
            "Idea or creating a new card). Requires create_posts."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "board_id": {"type": "string", "format": "uuid"},
                "title": {"type": "string", "maxLength": 255},
                "group": {"type": "string", "description": "Target Idea column UUID or name."},
                "tags": {"type": "array", "items": {"type": "string"}},
                "create_new": {"type": "boolean", "default": False},
            },
            "required": ["board_id"],
            "additionalProperties": False,
        },
        handler=_board_to_idea,
        required_permissions=("create_posts",),
    )
)


# ---------------------------------------------------------------------------
# Shot Inspiration & Clipper + Post Promotion
# ---------------------------------------------------------------------------


def _search_shot_inspiration(args: dict, context: dict[str, Any]) -> dict:
    # Ensure caller is an authorized workspace member on at least one workspace.
    resolve_candidates(args, context)

    query = str(args.get("query") or "").strip()
    provider_slug = str(args.get("provider") or "curated").strip().lower()
    limit_raw = args.get("limit", 12)
    if isinstance(limit_raw, bool) or not isinstance(limit_raw, int) or limit_raw < 1 or limit_raw > 25:
        raise JsonRpcError(INVALID_PARAMS, "limit must be an integer between 1 and 25")

    filters = {
        k: str(args.get(k) or "").strip()
        for k in ("framing", "lighting", "lens", "mood")
        if str(args.get(k) or "").strip()
    }

    if provider_slug == "all":
        all_shots = []
        for desc in list_providers():
            resp = search_provider(desc["slug"], query, filters=filters, limit=limit_raw)
            all_shots.extend(resp.to_dict()["results"])
        return wrap_text(
            {
                "providers": list_providers(),
                "provider": "all",
                "query": query,
                "results": all_shots[: limit_raw * 2],
            }
        )

    if get_provider(provider_slug) is None:
        valid = [d["slug"] for d in list_providers()] + ["all"]
        raise JsonRpcError(INVALID_PARAMS, f"Unknown shot provider {provider_slug!r}; choose from {valid}")

    resp = search_provider(provider_slug, query, filters=filters, limit=limit_raw)
    return wrap_text({"providers": list_providers(), **resp.to_dict()})


register_tool(
    Tool(
        name="search_shot_inspiration",
        category="shots",
        title="Search Shot Inspiration",
        description=(
            "Search Shot Inspiration cinematography libraries (curated built-in catalog, filmgrab, "
            "shotdeck, unsplash, or 'all') by visual mood, framing, lighting, or lens."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "query": {"type": "string", "maxLength": 200, "description": "Visual query, scene, or mood."},
                "provider": {
                    "type": "string",
                    "enum": ["curated", "filmgrab", "shotdeck", "unsplash", "all"],
                    "default": "curated",
                },
                "framing": {"type": "string"},
                "lighting": {"type": "string"},
                "lens": {"type": "string"},
                "mood": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 12},
            },
            "additionalProperties": False,
        },
        handler=_search_shot_inspiration,
        read_only=True,
        idempotent=True,
        open_world=True,
        example_prompt="Search Shot Inspiration for moody anamorphic neon close-up shots.",
    )
)


def _clip_shot_to_board(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")

    board = None
    if args.get("board_id"):
        board, scope = _get_board_for_context(args, context, args["board_id"])
    else:
        scope = resolve_scope(args, context, require_explicit_if_multi=True)
    require_perm(context, "create_posts", scope=scope)
    workspace = scope.workspace

    if args.get("media_asset_id"):
        parse_uuid(args["media_asset_id"], "media_asset_id")
    if args.get("parent_column_id"):
        if board is None:
            raise JsonRpcError(INVALID_PARAMS, "board_id is required when parent_column_id is set")
        parse_uuid(args["parent_column_id"], "parent_column_id")

    meta = args.get("meta") if isinstance(args.get("meta"), dict) else {}
    tags = parse_tags_list(args)

    try:
        result = clip_shot_to_workspace(
            workspace=workspace,
            user=actor_user(context),
            board=board,
            title=str(args.get("title") or "").strip(),
            provider=str(args.get("provider") or "custom").strip(),
            external_id=str(args.get("external_id") or "").strip(),
            source_url=str(args.get("source_url") or "").strip(),
            image_url=str(args.get("image_url") or "").strip(),
            media_asset_id=str(args.get("media_asset_id") or "").strip(),
            metadata=meta,
            tags=tags,
            x=args.get("x"),
            y=args.get("y"),
            parent_column_id=str(args.get("parent_column_id") or "").strip(),
            allow_metadata_only=bool(args.get("allow_metadata_only", False)),
        )
    except ShotClipError as exc:
        raise JsonRpcError(INVALID_PARAMS, exc.message) from exc

    return wrap_text(
        {
            "inspiration": serialize_shot_inspiration(result.inspiration),
            "board_item": serialize_item(result.board_item) if result.board_item else None,
            "notice": result.notice,
        }
    )


register_tool(
    Tool(
        name="clip_shot_to_board",
        category="shots",
        title="Clip Shot to Board",
        description=(
            "Save a cinematography reference shot (from an image URL, MediaAsset ID, or search result) "
            "into the workspace Shot Inspiration library and optionally drop it directly onto a Visual Canvas board "
            "with framing, lighting, lens, and set notes. Requires create_posts."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "board_id": {"type": "string", "format": "uuid"},
                "parent_column_id": {"type": "string", "format": "uuid"},
                "title": {"type": "string", "maxLength": 255},
                "provider": {"type": "string", "default": "custom"},
                "external_id": {"type": "string"},
                "source_url": {"type": "string"},
                "image_url": {"type": "string"},
                "media_asset_id": {"type": "string", "format": "uuid"},
                "meta": {
                    "type": "object",
                    "description": "Cinematography metadata: {film_source, director_dp, framing, lighting, lens, camera_motion, notes, attribution}.",
                },
                "tags": {"type": "array", "items": {"type": "string"}},
                "x": {"type": "number"},
                "y": {"type": "number"},
                "allow_metadata_only": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        handler=_clip_shot_to_board,
        open_world=True,
        required_permissions=("create_posts",),
    )
)


def _promote_board_to_post(args: dict, context: dict[str, Any]) -> dict:
    precheck_perm(args, context, "create_posts")
    if "board_id" not in args:
        raise JsonRpcError(INVALID_PARAMS, "board_id is required")
    board, scope = _get_board_for_context(args, context, args["board_id"])
    require_perm(context, "create_posts", scope=scope)
    # Enforce channel isolation: only attach social accounts allowlisted on this credential.
    # For workspace_only keys, this attaches [] (a workspace draft ready to assign accounts in UI).
    post = promote_board_to_post(
        board=board,
        user=actor_user(context),
        social_accounts=scope.allowlisted_accounts,
    )
    post = (
        type(post)
        .objects.prefetch_related("platform_posts__social_account", "media_attachments__media_asset")
        .get(id=post.id)
    )
    return wrap_text({"board_id": str(board.id), "post": serialize_post(post, scope)})


register_tool(
    Tool(
        name="promote_board_to_post",
        category="boards",
        title="Promote Board to Composer Draft",
        description=(
            "Compile a Visual Canvas board's script notes, checklists, shot references, and media assets "
            "into a Composer draft Post (strictly scoped to allowlisted accounts). Requires create_posts."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "board_id": {"type": "string", "format": "uuid"},
            },
            "required": ["board_id"],
            "additionalProperties": False,
        },
        handler=_promote_board_to_post,
        required_permissions=("create_posts",),
    )
)
