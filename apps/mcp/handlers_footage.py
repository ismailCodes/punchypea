"""MCP tools for searching & importing Google Drive footage via the Footage Indexer sidecar."""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError

from apps.mcp.context import (
    WORKSPACE_TARGET_PROPERTIES,
    actor_user,
    parse_tags_list,
    require_perm,
    resolve_media_folder,
    resolve_scope,
    serialize_media,
    wrap_text,
)
from apps.mcp.protocol import INTERNAL_ERROR, INVALID_PARAMS, JsonRpcError
from apps.mcp.tools import Tool, register_tool
from apps.media_library.footage_indexer import (
    FootageIndexerError,
    get_footage_indexer_client,
    import_drive_clip_to_workspace,
)
from apps.media_library.quotas import StorageQuotaExceededError


def _require_footage_client(organization: Any):
    client = get_footage_indexer_client(organization)
    if client is None:
        raise JsonRpcError(
            INVALID_PARAMS,
            "Drive Footage Visual Indexer integration is not configured for this organization.",
        )
    return client


def _get_drive_indexer_status(args: dict[str, Any], context: dict[str, Any]) -> dict:
    scope = resolve_scope(args, context)
    client = _require_footage_client(scope.workspace.organization)
    try:
        return wrap_text(client.get_status())
    except FootageIndexerError as exc:
        raise JsonRpcError(INTERNAL_ERROR, str(exc)) from exc


register_tool(
    Tool(
        name="get_drive_indexer_status",
        category="media",
        title="Get Drive Indexer Status",
        description=(
            "Check the Drive Footage Visual Indexer backend (Firebase Spark vs Local), "
            "indexed clip/frame counts, indexed folders, and daily Spark Free Tier write usage."
        ),
        input_schema={
            "type": "object",
            "properties": {**WORKSPACE_TARGET_PROPERTIES},
            "additionalProperties": False,
        },
        handler=_get_drive_indexer_status,
        read_only=True,
        idempotent=True,
        example_prompt="Check how many Google Drive clips are indexed and my Firebase Spark quota.",
    )
)


def _search_drive_footage(args: dict[str, Any], context: dict[str, Any]) -> dict:
    scope = resolve_scope(args, context)
    query = str(args.get("query") or "").strip()
    if not query:
        raise JsonRpcError(INVALID_PARAMS, "query must be a non-empty string")
    top_k = int(args.get("top_k") or 10)
    top_k = max(1, min(50, top_k))
    folder_filter = str(args.get("folder_filter") or "").strip() or None
    use_firestore_knn = bool(args.get("use_firestore_knn", False))

    client = _require_footage_client(scope.workspace.organization)
    try:
        data = client.search(
            query=query,
            top_k=top_k,
            folder_filter=folder_filter,
            use_firestore_knn=use_firestore_knn,
        )
    except FootageIndexerError as exc:
        raise JsonRpcError(INTERNAL_ERROR, str(exc)) from exc
    return wrap_text(data)


register_tool(
    Tool(
        name="search_drive_footage",
        category="media",
        title="Search Google Drive Footage",
        description=(
            "Search indexed Google Drive video clips by visual scene, object, or mood "
            "(e.g. 'rainy crosswalk at night', 'street market', 'sunset') using SigLIP 2 embeddings."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "query": {"type": "string", "minLength": 1, "maxLength": 400},
                "top_k": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
                "folder_filter": {"type": "string", "maxLength": 200},
                "use_firestore_knn": {"type": "boolean", "default": False},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        handler=_search_drive_footage,
        read_only=True,
        idempotent=True,
        example_prompt="Search my indexed Google Drive footage for rainy street crosswalks at night.",
    )
)


def _import_drive_clip_to_media(args: dict[str, Any], context: dict[str, Any]) -> dict:
    scope = resolve_scope(args, context)
    require_perm(context, "upload_media", scope=scope)
    drive_file_id = str(args.get("drive_file_id") or "").strip()
    if not drive_file_id:
        raise JsonRpcError(INVALID_PARAMS, "drive_file_id is required")

    workspace = scope.workspace
    folder = resolve_media_folder(workspace, args)
    tags = parse_tags_list(args) or None
    title = str(args.get("title") or "").strip()

    try:
        asset = import_drive_clip_to_workspace(
            organization=workspace.organization,
            workspace=workspace,
            user=actor_user(context),
            drive_file_id=drive_file_id,
            folder=folder,
            title=title,
            tags=tags,
        )
    except StorageQuotaExceededError as exc:
        raise JsonRpcError(
            INVALID_PARAMS,
            f"Storage quota exceeded: used={exc.used} limit={exc.limit} attempted={exc.attempted}",
        ) from exc
    except ValidationError as exc:
        raise JsonRpcError(INVALID_PARAMS, "; ".join(getattr(exc, "messages", [str(exc)]))) from exc
    except FootageIndexerError as exc:
        raise JsonRpcError(INTERNAL_ERROR, str(exc)) from exc

    return wrap_text(serialize_media(asset))


register_tool(
    Tool(
        name="import_drive_clip_to_media",
        category="media",
        title="Import Drive Clip to Media Library",
        description=(
            "Download a matched Google Drive video clip via the Footage Indexer sidecar "
            "and ingest it into the workspace Media Library as a MediaAsset."
        ),
        input_schema={
            "type": "object",
            "properties": {
                **WORKSPACE_TARGET_PROPERTIES,
                "drive_file_id": {"type": "string", "minLength": 1, "maxLength": 200},
                "folder_id": {"type": "string", "format": "uuid"},
                "title": {"type": "string", "maxLength": 255},
                "tags": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 50},
                    "maxItems": 20,
                },
            },
            "required": ["drive_file_id"],
            "additionalProperties": False,
        },
        handler=_import_drive_clip_to_media,
        open_world=True,
        required_permissions=("upload_media",),
        example_prompt="Import Drive clip <drive_file_id> into my Media Library.",
    )
)
