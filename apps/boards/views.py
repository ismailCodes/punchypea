"""Visual Canvas & Shot Inspiration views."""

from __future__ import annotations

import contextlib
import json
from typing import Any

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Max
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.common.validators import is_valid_hex_color
from apps.composer.models import Idea
from apps.media_library.models import MediaAsset
from apps.members.decorators import require_permission

from .models import Board, BoardEdge, BoardItem, ShotInspiration
from .providers import list_providers, search_provider
from .serializers import serialize_board_state, serialize_edge, serialize_item, serialize_shot_inspiration
from .services.palette import extract_color_palette
from .services.shot_clipper import ShotClipError, clip_shot_to_workspace
from .services.templates_catalog import (
    create_board_from_template,
    export_board_snapshot,
    list_board_templates,
    promote_board_to_post,
    seed_board_from_idea,
)


def _get_workspace_or_404(request, workspace_id):
    if not request.workspace or str(request.workspace.id) != str(workspace_id):
        raise Http404
    return request.workspace


def _can_edit_boards(request) -> bool:
    membership = getattr(request, "workspace_membership", None)
    if not membership:
        return False
    return bool(membership.effective_permissions.get("create_posts", False))


def _parse_json_body(request) -> dict[str, Any] | None:
    if not request.body:
        return {}
    try:
        data = json.loads(request.body)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _reindex_column_items(column_item: BoardItem) -> None:
    siblings = list(column_item.column_items.order_by("position", "created_at"))
    for idx, child in enumerate(siblings):
        if child.position != idx:
            child.position = idx
            child.save(update_fields=["position", "updated_at"])


@login_required
@require_GET
def board_list(request, workspace_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    boards = (
        Board.objects.for_workspace(workspace.id)
        .filter(parent_board__isnull=True, is_archived=False)
        .select_related("idea", "created_by")
        .annotate(item_count=Count("items"))
        .order_by("-updated_at")
    )
    inspirations = (
        ShotInspiration.objects.for_workspace(workspace.id).select_related("media_asset").order_by("-created_at")[:12]
    )
    return render(
        request,
        "boards/board_list.html",
        {
            "workspace": workspace,
            "boards": boards,
            "templates": list_board_templates(),
            "inspirations": [serialize_shot_inspiration(s) for s in inspirations],
            "can_edit": _can_edit_boards(request),
            "providers": list_providers(),
        },
    )


@login_required
@require_permission("create_posts")
@require_POST
def board_create(request, workspace_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    if request.content_type and "application/json" in request.content_type:
        data = _parse_json_body(request)
        if data is None:
            return JsonResponse({"error": "Invalid JSON body."}, status=400)
        title = str(data.get("title") or "").strip()
        template_key = str(data.get("template_key") or "youtube_preproduction").strip()
        parent_board_id = str(data.get("parent_board_id") or "").strip()
    else:
        title = (request.POST.get("title") or "").strip()
        template_key = (request.POST.get("template_key") or "youtube_preproduction").strip()
        parent_board_id = (request.POST.get("parent_board_id") or "").strip()

    parent_board = None
    if parent_board_id:
        parent_board = get_object_or_404(Board, id=parent_board_id, workspace=workspace, is_archived=False)

    board = create_board_from_template(
        workspace=workspace,
        user=request.user,
        template_key=template_key,
        title=title,
        parent_board=parent_board,
    )
    board_url = reverse("boards:board_detail", kwargs={"workspace_id": workspace.id, "board_id": board.id})
    if request.content_type and "application/json" in request.content_type:
        return JsonResponse({"ok": True, "board_id": str(board.id), "url": board_url}, status=201)
    return redirect(board_url)


@login_required
@require_http_methods(["GET", "POST"])
def idea_open_canvas(request, workspace_id, idea_id):
    """Open an Idea's linked Canvas board, creating & seeding one on first visit."""
    workspace = _get_workspace_or_404(request, workspace_id)
    idea = get_object_or_404(Idea, id=idea_id, workspace=workspace)

    existing = (
        Board.objects.for_workspace(workspace.id)
        .filter(idea=idea, parent_board__isnull=True, is_archived=False)
        .order_by("-updated_at")
        .first()
    )
    if existing:
        return redirect("boards:board_detail", workspace_id=workspace.id, board_id=existing.id)

    if not _can_edit_boards(request):
        raise PermissionDenied("Permission denied: create_posts")

    board, _ = seed_board_from_idea(workspace=workspace, user=request.user, idea=idea)
    return redirect("boards:board_detail", workspace_id=workspace.id, board_id=board.id)


@login_required
@require_GET
def board_detail(request, workspace_id, board_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    board = get_object_or_404(Board, id=board_id, workspace=workspace, is_archived=False)
    state = serialize_board_state(board)

    media_assets = [
        {
            "id": str(asset.id),
            "title": asset.title or asset.filename,
            "filename": asset.filename,
            "url": asset.file.url if asset.file else "",
            "media_type": asset.media_type,
        }
        for asset in MediaAsset.objects.for_workspace_with_shared(
            workspace_id=workspace.id,
            organization_id=workspace.organization_id,
        )
        .filter(media_type=MediaAsset.MediaType.IMAGE)
        .order_by("-created_at")[:40]
        if asset.file
    ]
    saved_shots = [
        serialize_shot_inspiration(s)
        for s in ShotInspiration.objects.for_workspace(workspace.id).select_related("media_asset")[:24]
    ]

    return render(
        request,
        "boards/board_detail.html",
        {
            "workspace": workspace,
            "board": board,
            "can_edit": _can_edit_boards(request),
            "initial_state": state,
            "providers": list_providers(),
            "media_assets": media_assets,
            "saved_shots": saved_shots,
            "api_endpoints": {
                "state": reverse("boards:board_state", kwargs={"workspace_id": workspace.id, "board_id": board.id}),
                "update": reverse("boards:board_update", kwargs={"workspace_id": workspace.id, "board_id": board.id}),
                "delete": reverse("boards:board_delete", kwargs={"workspace_id": workspace.id, "board_id": board.id}),
                "snapshot": reverse(
                    "boards:board_snapshot", kwargs={"workspace_id": workspace.id, "board_id": board.id}
                ),
                "promote": reverse(
                    "boards:promote_to_post", kwargs={"workspace_id": workspace.id, "board_id": board.id}
                ),
                "items": reverse("boards:item_create", kwargs={"workspace_id": workspace.id, "board_id": board.id}),
                "edges": reverse("boards:edge_create", kwargs={"workspace_id": workspace.id, "board_id": board.id}),
                "shotSearch": reverse("boards:shot_search", kwargs={"workspace_id": workspace.id}),
                "shotClip": reverse("boards:shot_clip", kwargs={"workspace_id": workspace.id}),
                "shotLibrary": reverse("boards:shot_library", kwargs={"workspace_id": workspace.id}),
            },
        },
    )


@login_required
@require_GET
def board_state(request, workspace_id, board_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    board = get_object_or_404(Board, id=board_id, workspace=workspace, is_archived=False)
    return JsonResponse(serialize_board_state(board))


@login_required
@require_permission("create_posts")
@require_http_methods(["POST", "PATCH"])
def board_update(request, workspace_id, board_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    board = get_object_or_404(Board, id=board_id, workspace=workspace, is_archived=False)
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)

    updated_fields: list[str] = []
    if "title" in data:
        new_title = str(data.get("title") or "").strip()
        if not new_title:
            return JsonResponse({"error": "Board title cannot be empty."}, status=400)
        board.title = new_title[:255]
        updated_fields.append("title")

    if "description" in data:
        board.description = str(data.get("description") or "")
        updated_fields.append("description")

    if "viewport" in data and isinstance(data["viewport"], dict):
        vp = data["viewport"]
        try:
            zoom = max(0.35, min(2.0, float(vp.get("zoom", 1.0))))
            vx = float(vp.get("x", 0.0))
            vy = float(vp.get("y", 0.0))
        except (TypeError, ValueError):
            return JsonResponse({"error": "Invalid viewport coordinates."}, status=400)
        board.viewport_json = {"x": vx, "y": vy, "zoom": zoom}
        updated_fields.append("viewport_json")

    if updated_fields:
        updated_fields.append("updated_at")
        board.save(update_fields=updated_fields)

    return JsonResponse({"ok": True, "board": serialize_board_state(board)["board"]})


@login_required
@require_permission("create_posts")
@require_http_methods(["POST", "DELETE"])
def board_delete(request, workspace_id, board_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    board = get_object_or_404(Board, id=board_id, workspace=workspace, is_archived=False)
    parent_id = board.parent_board_id
    board.is_archived = True
    board.save(update_fields=["is_archived", "updated_at"])
    redirect_url = (
        reverse("boards:board_detail", kwargs={"workspace_id": workspace.id, "board_id": parent_id})
        if parent_id
        else reverse("boards:board_list", kwargs={"workspace_id": workspace.id})
    )
    if request.content_type and "application/json" in request.content_type or request.method == "DELETE":
        return JsonResponse({"ok": True, "redirect_url": redirect_url})
    return redirect(redirect_url)


@login_required
@require_GET
def board_snapshot(request, workspace_id, board_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    board = get_object_or_404(Board, id=board_id, workspace=workspace, is_archived=False)
    snapshot = export_board_snapshot(board)
    resp = JsonResponse(snapshot, json_dumps_params={"indent": 2})
    if request.GET.get("download") == "1":
        resp["Content-Disposition"] = f'attachment; filename="board-{board.id}.json"'
    return resp


@login_required
@require_permission("create_posts")
@require_POST
def promote_to_post(request, workspace_id, board_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    board = get_object_or_404(Board, id=board_id, workspace=workspace, is_archived=False)
    post = promote_board_to_post(board=board, user=request.user)
    compose_url = reverse("composer:compose_edit", kwargs={"workspace_id": workspace.id, "post_id": post.id})
    if request.content_type and "application/json" in request.content_type:
        return JsonResponse({"ok": True, "post_id": str(post.id), "compose_url": compose_url})
    return redirect(compose_url)


@login_required
@require_permission("create_posts")
@require_POST
def item_create(request, workspace_id, board_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    board = get_object_or_404(Board, id=board_id, workspace=workspace, is_archived=False)
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)

    kind = str(data.get("kind") or BoardItem.Kind.NOTE).strip()
    if kind not in dict(BoardItem.Kind.choices):
        return JsonResponse({"error": f"Unsupported item kind '{kind}'."}, status=400)

    color = str(data.get("color") or "").strip()
    if color and not is_valid_hex_color(color):
        return JsonResponse({"error": "Color must be a 6-digit hex code like #4F46E5."}, status=400)

    parent_col = None
    parent_col_id = str(data.get("parent_column_id") or "").strip()
    if parent_col_id:
        parent_col = board.items.filter(id=parent_col_id, kind=BoardItem.Kind.COLUMN).first()
        if not parent_col:
            return JsonResponse({"error": "Target column not found on this board."}, status=404)
        if kind == BoardItem.Kind.COLUMN:
            return JsonResponse({"error": "Columns cannot be nested inside columns."}, status=400)

    media_asset = None
    media_asset_id = str(data.get("media_asset_id") or "").strip()
    if media_asset_id:
        media_asset = (
            MediaAsset.objects.for_workspace_with_shared(
                workspace_id=workspace.id,
                organization_id=workspace.organization_id,
            )
            .filter(id=media_asset_id)
            .first()
        )
        if not media_asset:
            return JsonResponse({"error": "Selected media asset was not found."}, status=404)

    payload = data.get("payload")
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        return JsonResponse({"error": "payload must be an object."}, status=400)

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

    title = str(data.get("title") or "").strip()[:255]
    if not title and kind == BoardItem.Kind.COLUMN:
        title = "New Column"
    elif not title and kind == BoardItem.Kind.SUBBOARD:
        title = "New Sub-Board"
    elif not title and kind == BoardItem.Kind.CHECKLIST:
        title = "Checklist"
    elif not title and kind == BoardItem.Kind.SWATCH:
        title = "Color Palette"

    is_unsorted = bool(data.get("is_unsorted", False))
    if is_unsorted:
        parent_col = None

    with transaction.atomic():
        target_board = None
        if kind == BoardItem.Kind.SUBBOARD:
            tb_id = str(data.get("target_board_id") or "").strip()
            if tb_id:
                target_board = get_object_or_404(Board, id=tb_id, workspace=workspace, is_archived=False)
            else:
                target_board = create_board_from_template(
                    workspace=workspace,
                    user=request.user,
                    template_key="blank",
                    title=title,
                    parent_board=board,
                )

        pos = 0
        if parent_col:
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
            x=float(data.get("x", 120.0)),
            y=float(data.get("y", 120.0)),
            width=float(data.get("width", default_widths.get(kind, 280.0))),
            height=float(data.get("height", default_heights.get(kind, 180.0))),
            z_index=max_z + 1,
            color=color,
            is_unsorted=is_unsorted,
            payload_json=payload,
        )

    sub_counts = {str(target_board.id): target_board.items.count()} if target_board else None
    return JsonResponse({"ok": True, "item": serialize_item(item, subboard_counts=sub_counts)}, status=201)


@login_required
@require_permission("create_posts")
@require_http_methods(["POST", "PATCH", "DELETE"])
def item_update(request, workspace_id, board_id, item_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    board = get_object_or_404(Board, id=board_id, workspace=workspace, is_archived=False)
    item = get_object_or_404(BoardItem, id=item_id, board=board)

    if request.method == "DELETE":
        old_col = item.parent_column
        with transaction.atomic():
            # Detach items inside deleted column back onto the freeform canvas.
            if item.kind == BoardItem.Kind.COLUMN:
                for idx, child in enumerate(item.column_items.order_by("position", "created_at")):
                    child.parent_column = None
                    child.x = item.x + 12
                    child.y = item.y + 64 + idx * 140
                    child.save(update_fields=["parent_column", "x", "y", "updated_at"])
            item.delete()
            if old_col:
                _reindex_column_items(old_col)
        return JsonResponse({"ok": True, "deleted_id": str(item_id)})

    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)

    if data.get("action") == "delete":
        old_col = item.parent_column
        item.delete()
        if old_col:
            _reindex_column_items(old_col)
        return JsonResponse({"ok": True, "deleted_id": str(item_id)})

    old_col = item.parent_column
    new_col = old_col

    if "title" in data:
        item.title = str(data.get("title") or "").strip()[:255]
    if "color" in data:
        col_val = str(data.get("color") or "").strip()
        if col_val and not is_valid_hex_color(col_val):
            return JsonResponse({"error": "Invalid hex color."}, status=400)
        item.color = col_val

    for num_field in ("x", "y", "width", "height"):
        if num_field in data:
            try:
                val = float(data[num_field])
            except (TypeError, ValueError):
                return JsonResponse({"error": f"Invalid numeric field '{num_field}'."}, status=400)
            if num_field == "width":
                val = max(180.0, min(900.0, val))
            if num_field == "height":
                val = max(80.0, min(1400.0, val))
            setattr(item, num_field, val)

    if "z_index" in data:
        with contextlib.suppress(TypeError, ValueError):
            item.z_index = int(data["z_index"])

    if "payload" in data:
        if not isinstance(data["payload"], dict):
            return JsonResponse({"error": "payload must be an object."}, status=400)
        item.payload_json = data["payload"]

    if "is_unsorted" in data:
        item.is_unsorted = bool(data["is_unsorted"])
        if item.is_unsorted:
            new_col = None

    if "parent_column_id" in data:
        raw_col_id = data.get("parent_column_id")
        if raw_col_id in (None, ""):
            new_col = None
        else:
            if item.kind == BoardItem.Kind.COLUMN:
                return JsonResponse({"error": "Columns cannot be placed inside other columns."}, status=400)
            new_col = board.items.filter(id=str(raw_col_id), kind=BoardItem.Kind.COLUMN).first()
            if not new_col:
                return JsonResponse({"error": "Target column not found on this board."}, status=404)
            item.is_unsorted = False

    with transaction.atomic():
        item.parent_column = new_col
        if "position" in data:
            with contextlib.suppress(TypeError, ValueError):
                item.position = max(0, int(data["position"]))
        elif new_col and new_col != old_col:
            max_pos = new_col.column_items.exclude(id=item.id).aggregate(m=Max("position"))["m"]
            item.position = (max_pos + 1) if max_pos is not None else 0

        item.save()

        if new_col and "position" in data:
            siblings = list(new_col.column_items.exclude(id=item.id).order_by("position", "created_at"))
            insert_idx = min(item.position, len(siblings))
            siblings.insert(insert_idx, item)
            for idx, child in enumerate(siblings):
                if child.position != idx:
                    child.position = idx
                    child.save(update_fields=["position", "updated_at"])
        if old_col and old_col != new_col:
            _reindex_column_items(old_col)

    sub_counts = {str(item.target_board_id): item.target_board.items.count()} if item.target_board_id else None
    return JsonResponse({"ok": True, "item": serialize_item(item, subboard_counts=sub_counts)})


@login_required
@require_permission("create_posts")
@require_POST
def item_extract_palette(request, workspace_id, board_id, item_id):
    """Extract a 5-color grading palette from an item's attached MediaAsset and optionally spawn a Swatch card."""
    workspace = _get_workspace_or_404(request, workspace_id)
    board = get_object_or_404(Board, id=board_id, workspace=workspace, is_archived=False)
    item = get_object_or_404(BoardItem.objects.select_related("media_asset"), id=item_id, board=board)

    palette: list[dict[str, str]] = []
    if item.media_asset and item.media_asset.file:
        with contextlib.suppress(Exception), item.media_asset.file.open("rb") as fp:
            palette = extract_color_palette(fp.read(), num_colors=5)

    if not palette:
        existing_named = (item.payload_json or {}).get("palette_named") or []
        if existing_named:
            palette = existing_named

    if not palette:
        return JsonResponse({"error": "No image bytes available on this item to extract a palette."}, status=400)

    payload = dict(item.payload_json or {})
    payload["palette"] = [c["hex"] for c in palette]
    payload["palette_named"] = palette
    item.payload_json = payload
    item.save(update_fields=["payload_json", "updated_at"])

    swatch_item = None
    data = _parse_json_body(request) or {}
    if data.get("spawn_swatch"):
        max_z = board.items.aggregate(m=Max("z_index"))["m"] or 1
        swatch_item = BoardItem.objects.create(
            board=board,
            kind=BoardItem.Kind.SWATCH,
            title=f"{item.title or 'Frame'} Palette"[:255],
            x=item.x + item.width + 24,
            y=item.y,
            width=280,
            height=220,
            z_index=max_z + 1,
            payload_json={"colors": palette, "source_label": item.title or "Extracted Grade"},
        )

    return JsonResponse(
        {
            "ok": True,
            "palette": palette,
            "item": serialize_item(item),
            "swatch_item": serialize_item(swatch_item) if swatch_item else None,
        }
    )


@login_required
@require_permission("create_posts")
@require_POST
def edge_create(request, workspace_id, board_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    board = get_object_or_404(Board, id=board_id, workspace=workspace, is_archived=False)
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)

    from_id = str(data.get("from_item_id") or "").strip()
    to_id = str(data.get("to_item_id") or "").strip()
    if not from_id or not to_id or from_id == to_id:
        return JsonResponse({"error": "Choose two distinct items on this board to connect."}, status=400)

    from_item = board.items.filter(id=from_id).first()
    to_item = board.items.filter(id=to_id).first()
    if not from_item or not to_item:
        return JsonResponse({"error": "Both items must exist on this board."}, status=404)

    style = str(data.get("style") or BoardEdge.Style.CURVED).strip()
    if style not in dict(BoardEdge.Style.choices):
        style = BoardEdge.Style.CURVED

    color = str(data.get("color") or "#4F46E5").strip()
    if color and not is_valid_hex_color(color):
        return JsonResponse({"error": "Invalid edge hex color."}, status=400)

    edge = BoardEdge.objects.create(
        board=board,
        from_item=from_item,
        to_item=to_item,
        label=str(data.get("label") or "").strip()[:120],
        style=style,
        color=color or "#4F46E5",
    )
    return JsonResponse({"ok": True, "edge": serialize_edge(edge)}, status=201)


@login_required
@require_permission("create_posts")
@require_http_methods(["POST", "DELETE"])
def edge_delete(request, workspace_id, board_id, edge_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    board = get_object_or_404(Board, id=board_id, workspace=workspace, is_archived=False)
    edge = get_object_or_404(BoardEdge, id=edge_id, board=board)
    edge.delete()
    return JsonResponse({"ok": True, "deleted_id": str(edge_id)})


@login_required
@require_GET
def shot_search(request, workspace_id):
    _get_workspace_or_404(request, workspace_id)
    provider_slug = (request.GET.get("provider") or "curated").strip().lower()
    query = (request.GET.get("q") or "").strip()
    filters = {
        "framing": (request.GET.get("framing") or "").strip(),
        "lighting": (request.GET.get("lighting") or "").strip(),
        "lens": (request.GET.get("lens") or "").strip(),
        "mood": (request.GET.get("mood") or "").strip(),
    }
    response = search_provider(provider_slug, query, filters=filters)
    return JsonResponse(response.to_dict())


@login_required
@require_GET
def shot_library(request, workspace_id):
    workspace = _get_workspace_or_404(request, workspace_id)
    shots = [
        serialize_shot_inspiration(s)
        for s in ShotInspiration.objects.for_workspace(workspace.id).select_related("media_asset")[:30]
    ]
    media_assets = [
        {
            "id": str(asset.id),
            "title": asset.title or asset.filename,
            "filename": asset.filename,
            "url": asset.file.url if asset.file else "",
        }
        for asset in MediaAsset.objects.for_workspace_with_shared(
            workspace_id=workspace.id,
            organization_id=workspace.organization_id,
        )
        .filter(media_type=MediaAsset.MediaType.IMAGE)
        .order_by("-created_at")[:30]
        if asset.file
    ]
    return JsonResponse({"shots": shots, "media_assets": media_assets})


@login_required
@require_permission("create_posts")
@require_POST
def shot_clip(request, workspace_id):
    workspace = _get_workspace_or_404(request, workspace_id)

    if request.content_type and "multipart/form-data" in request.content_type:
        data: dict[str, Any] = request.POST.dict()
        uploaded_file = request.FILES.get("file")
        raw_palette = data.get("palette")
        preset_palette = []
        if raw_palette:
            with contextlib.suppress(ValueError, TypeError):
                preset_palette = json.loads(raw_palette)
        meta = {
            "film_source": data.get("film_source", ""),
            "director_dp": data.get("director_dp", ""),
            "framing": data.get("framing", ""),
            "lighting": data.get("lighting", ""),
            "lens": data.get("lens", ""),
            "camera_motion": data.get("camera_motion", ""),
            "notes": data.get("notes", ""),
            "attribution": data.get("attribution", ""),
        }
    else:
        parsed = _parse_json_body(request)
        if parsed is None:
            return JsonResponse({"error": "Invalid JSON body."}, status=400)
        data = parsed
        uploaded_file = None
        preset_palette = data.get("palette") if isinstance(data.get("palette"), list) else []
        meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}

    board = None
    board_id = str(data.get("board_id") or "").strip()
    if board_id:
        board = get_object_or_404(Board, id=board_id, workspace=workspace, is_archived=False)

    try:
        x_val = float(data["x"]) if data.get("x") not in (None, "") else None
        y_val = float(data["y"]) if data.get("y") not in (None, "") else None
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid canvas coordinates."}, status=400)

    try:
        clip_res = clip_shot_to_workspace(
            workspace=workspace,
            user=request.user,
            board=board,
            title=str(data.get("title") or ""),
            provider=str(data.get("provider") or "custom"),
            external_id=str(data.get("external_id") or ""),
            source_url=str(data.get("source_url") or ""),
            image_url=str(data.get("image_url") or ""),
            uploaded_file=uploaded_file,
            media_asset_id=str(data.get("media_asset_id") or ""),
            metadata=meta,
            preset_palette=preset_palette,
            x=x_val,
            y=y_val,
            parent_column_id=str(data.get("parent_column_id") or ""),
            allow_metadata_only=str(data.get("allow_metadata_only") or "").lower() in ("1", "true", "yes"),
        )
    except ShotClipError as exc:
        return JsonResponse(
            {"error": exc.message, "blocked_remote": exc.blocked_remote},
            status=exc.status_code,
        )

    return JsonResponse(
        {
            "ok": True,
            "inspiration": serialize_shot_inspiration(clip_res.inspiration),
            "item": serialize_item(clip_res.board_item) if clip_res.board_item else None,
            "palette": clip_res.palette,
            "notice": clip_res.notice,
        },
        status=201,
    )
