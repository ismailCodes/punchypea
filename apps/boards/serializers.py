"""JSON serializers for Visual Canvas & Shot Inspiration state."""

from __future__ import annotations

from typing import Any

from django.db.models import Count
from django.urls import reverse

from apps.boards.models import Board, BoardEdge, BoardItem, ShotInspiration
from apps.common.validators import is_valid_hex_color


def normalize_swatch_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize manual Color Swatch card payloads using 6-digit hex colors."""
    out = dict(payload)
    if "colors" not in out:
        return out
    raw_colors = out["colors"]
    if not isinstance(raw_colors, list):
        raise ValueError("Swatch colors must be a list.")

    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in raw_colors:
        hx = ""
        label = ""
        if isinstance(entry, str):
            hx = entry.strip().upper()
        elif isinstance(entry, dict):
            hx = str(entry.get("hex") or "").strip().upper()
            label = str(entry.get("name") or "").strip()[:60]
        else:
            raise ValueError("Each swatch color must be a hex string or {hex, name} object.")
        if not hx:
            continue
        if not is_valid_hex_color(hx):
            raise ValueError("Swatch colors must be 6-digit hex codes like #4F46E5.")
        if hx in seen:
            continue
        seen.add(hx)
        normalized.append({"hex": hx, "name": label or hx})
    out["colors"] = normalized
    return out


def serialize_board_summary(board: Board) -> dict[str, Any]:
    return {
        "id": str(board.id),
        "title": board.title,
        "description": board.description,
        "template_key": board.template_key,
        "parent_board_id": str(board.parent_board_id) if board.parent_board_id else None,
        "idea_id": str(board.idea_id) if board.idea_id else None,
        "viewport": board.viewport_json or {"x": 0, "y": 0, "zoom": 1.0},
        "updated_at": board.updated_at.isoformat() if board.updated_at else "",
        "url": reverse("boards:board_detail", kwargs={"workspace_id": board.workspace_id, "board_id": board.id}),
    }


def serialize_item(item: BoardItem, *, subboard_counts: dict[str, int] | None = None) -> dict[str, Any]:
    payload = dict(item.payload_json or {})
    media_url = ""
    if item.media_asset and item.media_asset.file:
        media_url = item.media_asset.file.url
        if not payload.get("image_url"):
            payload["image_url"] = media_url

    target_info = None
    if item.target_board:
        tb_id = str(item.target_board_id)
        target_info = {
            "id": tb_id,
            "title": item.target_board.title,
            "item_count": (subboard_counts or {}).get(tb_id, 0),
            "url": reverse(
                "boards:board_detail",
                kwargs={"workspace_id": item.board.workspace_id, "board_id": item.target_board_id},
            ),
        }

    return {
        "id": str(item.id),
        "board_id": str(item.board_id),
        "kind": item.kind,
        "title": item.title,
        "parent_column_id": str(item.parent_column_id) if item.parent_column_id else None,
        "target_board_id": str(item.target_board_id) if item.target_board_id else None,
        "target_board": target_info,
        "media_asset_id": str(item.media_asset_id) if item.media_asset_id else None,
        "media_url": media_url,
        "position": item.position,
        "x": float(item.x),
        "y": float(item.y),
        "width": float(item.width),
        "height": float(item.height),
        "z_index": item.z_index,
        "color": item.color,
        "is_unsorted": bool(item.is_unsorted),
        "payload": payload,
    }


def serialize_edge(edge: BoardEdge) -> dict[str, Any]:
    return {
        "id": str(edge.id),
        "from_item_id": str(edge.from_item_id),
        "to_item_id": str(edge.to_item_id),
        "label": edge.label,
        "style": edge.style,
        "color": edge.color or "#4F46E5",
    }


def serialize_shot_inspiration(shot: ShotInspiration) -> dict[str, Any]:
    meta = shot.metadata_json or {}
    img_url = shot.image_url or str(meta.get("preview_data_uri") or "")
    if shot.media_asset and shot.media_asset.file:
        img_url = shot.media_asset.file.url
    return {
        "id": str(shot.id),
        "provider": shot.provider,
        "external_id": shot.external_id,
        "title": shot.title,
        "source_url": shot.source_url,
        "image_url": img_url,
        "media_asset_id": str(shot.media_asset_id) if shot.media_asset_id else None,
        "meta": meta,
        "tags": shot.tags or [],
        "created_at": shot.created_at.isoformat() if shot.created_at else "",
    }


def serialize_board_state(board: Board) -> dict[str, Any]:
    """Serialize full board graph, breadcrumbs, items, and edges for the Canvas client."""
    items = list(
        board.items.select_related("media_asset", "target_board").order_by("position", "z_index", "created_at")
    )
    target_ids = [item.target_board_id for item in items if item.target_board_id]
    subboard_counts: dict[str, int] = {}
    if target_ids:
        rows = BoardItem.objects.filter(board_id__in=target_ids).values("board_id").annotate(c=Count("id"))
        subboard_counts = {str(r["board_id"]): r["c"] for r in rows}

    edges = list(board.edges.all().order_by("created_at"))
    breadcrumbs = [
        {
            "id": str(b.id),
            "title": b.title,
            "url": reverse("boards:board_detail", kwargs={"workspace_id": board.workspace_id, "board_id": b.id}),
        }
        for b in board.ancestors()
    ]
    breadcrumbs.append(
        {
            "id": str(board.id),
            "title": board.title,
            "url": reverse("boards:board_detail", kwargs={"workspace_id": board.workspace_id, "board_id": board.id}),
        }
    )

    return {
        "board": serialize_board_summary(board),
        "breadcrumbs": breadcrumbs,
        "items": [serialize_item(item, subboard_counts=subboard_counts) for item in items],
        "edges": [serialize_edge(edge) for edge in edges],
    }
