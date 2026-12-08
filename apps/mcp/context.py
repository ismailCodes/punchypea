"""Shared multi-workspace context, RBAC, and serialization helpers for MCP."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

from django.db.models import Exists, OuterRef, Q
from django.utils.text import slugify

from apps.api.pagination import decode_offset_cursor
from apps.api.schemas import MediaAssetResponse, PostResponse
from apps.api.scoping import (
    ScopeError,
    WorkspaceScope,
    get_accessible_scopes,
    resolve_candidate_scopes,
    resolve_workspace_scope,
)
from apps.api_keys.models import ApiKey
from apps.composer.models import PlatformPost, Post
from apps.mcp.protocol import INVALID_PARAMS, JsonRpcError
from apps.social_accounts.models import SocialAccount

WORKSPACE_TARGET_PROPERTIES: dict[str, dict[str, Any]] = {
    "workspace_id": {
        "type": "string",
        "format": "uuid",
        "description": (
            "Optional target workspace UUID (see list_workspaces). "
            "Required when a multi-workspace key performs a workspace-creating mutation."
        ),
    },
    "workspace_slug": {
        "type": "string",
        "description": "Optional target workspace slug or exact name (alternative to workspace_id).",
    },
}


def wrap_text(payload: Any) -> dict:
    """Return MCP's text-content envelope around a JSON-serializable value."""
    return {
        "content": [{"type": "text", "text": json.dumps(payload, default=str)}],
        "isError": False,
    }


def parse_uuid(value: Any, field_name: str) -> UUID:
    if not isinstance(value, str):
        raise JsonRpcError(INVALID_PARAMS, f"{field_name} must be a string UUID")
    try:
        return UUID(value)
    except (TypeError, ValueError) as exc:
        raise JsonRpcError(INVALID_PARAMS, f"{field_name} is not a valid UUID") from exc


def parse_iso_datetime(value: Any, field_name: str) -> datetime:
    if not isinstance(value, str):
        raise JsonRpcError(INVALID_PARAMS, f"{field_name} must be a string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise JsonRpcError(INVALID_PARAMS, f"{field_name} must be ISO 8601") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def parse_iso_date(value: Any, field_name: str) -> date:
    if not isinstance(value, str):
        raise JsonRpcError(INVALID_PARAMS, f"{field_name} must be an ISO YYYY-MM-DD date string")
    try:
        return date.fromisoformat(value.strip())
    except (TypeError, ValueError) as exc:
        raise JsonRpcError(INVALID_PARAMS, f"{field_name} must be YYYY-MM-DD") from exc


def get_scopes(context: dict[str, Any]) -> list[WorkspaceScope]:
    cached = context.get("_accessible_scopes")
    if cached is not None:
        return cached
    scopes = get_accessible_scopes(context["api_key"])
    context["_accessible_scopes"] = scopes
    return scopes


def activate_scope(context: dict[str, Any], scope: WorkspaceScope) -> WorkspaceScope:
    """Bind resolved ``scope`` onto ``context`` and ``request`` for audit/usage."""
    context["active_scope"] = scope
    context["workspace"] = scope.workspace
    req = context.get("request")
    if req is not None:
        req.workspace = scope.workspace
    return scope


def resolve_scope(
    args: dict[str, Any],
    context: dict[str, Any],
    *,
    require_explicit_if_multi: bool = False,
) -> WorkspaceScope:
    """Resolve one target WorkspaceScope from args or credential defaults."""
    scopes = get_scopes(context)
    try:
        scope = resolve_workspace_scope(
            context["api_key"],
            workspace_id=args.get("workspace_id"),
            workspace_slug=args.get("workspace_slug"),
            require_explicit_if_multi=require_explicit_if_multi,
            scopes=scopes,
        )
    except ScopeError as exc:
        raise JsonRpcError(INVALID_PARAMS, exc.message) from exc
    return activate_scope(context, scope)


def resolve_candidates(args: dict[str, Any], context: dict[str, Any]) -> list[WorkspaceScope]:
    """Resolve either the explicitly targeted workspace or all accessible workspaces."""
    scopes = get_scopes(context)
    try:
        candidates = resolve_candidate_scopes(
            context["api_key"],
            workspace_id=args.get("workspace_id"),
            workspace_slug=args.get("workspace_slug"),
            scopes=scopes,
        )
    except ScopeError as exc:
        raise JsonRpcError(INVALID_PARAMS, exc.message) from exc
    if len(candidates) == 1:
        activate_scope(context, candidates[0])
    return candidates


def resolve_list_scopes(args: dict[str, Any], context: dict[str, Any]) -> list[WorkspaceScope]:
    """Resolve target workspace(s) for list tools.

    * Explicit ``workspace_id`` / ``workspace_slug`` -> ``[target]``.
    * OAuth without explicit target -> ``[default_scope]`` (preserving active-workspace behavior).
    * Single-workspace API key -> ``[default_scope]``.
    * Multi-workspace API key without target -> all accessible scopes.
    """
    if args.get("workspace_id") or args.get("workspace_slug"):
        return [resolve_scope(args, context)]
    api_key = context["api_key"]
    if getattr(api_key, "is_oauth", False):
        return [resolve_scope(args, context)]
    scopes = get_scopes(context)
    if not scopes:
        raise JsonRpcError(INVALID_PARAMS, "No accessible workspaces for this credential.")
    if len(scopes) == 1:
        activate_scope(context, scopes[0])
    return scopes


def require_scope_perm(scope: WorkspaceScope, permission_key: str) -> None:
    if not scope.effective_permissions.get(permission_key, False):
        raise JsonRpcError(INVALID_PARAMS, f"Permission denied: {permission_key}")


def require_perm(context: dict[str, Any], permission_key: str, *, scope: WorkspaceScope | None = None) -> None:
    """Check ``permission_key`` against resolved ``scope`` or fallback ``context['membership']``."""
    if scope is not None:
        require_scope_perm(scope, permission_key)
        return
    active = context.get("active_scope")
    if active is not None:
        require_scope_perm(active, permission_key)
        return
    membership = context.get("membership")
    if not membership or not membership.effective_permissions.get(permission_key, False):
        raise JsonRpcError(INVALID_PARAMS, f"Permission denied: {permission_key}")


def actor_user(context: dict[str, Any]) -> Any:
    """Return the acting User (or None) for ``context['api_key']`` / OAuth actor."""
    api_key = context.get("api_key")
    if api_key is None:
        return None
    if getattr(api_key, "issued_by_id", None):
        return getattr(api_key, "issued_by", None)
    return getattr(api_key, "user", None)


def precheck_perm(args: dict[str, Any], context: dict[str, Any], permission_key: str) -> WorkspaceScope | None:
    """Eagerly enforce ``permission_key`` before deeper argument validation.

    Returns the resolved ``WorkspaceScope`` when known unambiguously (explicit target,
    single-workspace key, or OAuth default fallback), or ``None`` when a multi-workspace
    key will resolve the target workspace from an entity ID (at which point the handler
    MUST call ``require_perm(context, permission_key, scope=resolved_scope)``).
    """
    if args.get("workspace_id") or args.get("workspace_slug"):
        scope = resolve_scope(args, context)
        require_scope_perm(scope, permission_key)
        return scope
    api_key = context.get("api_key")
    if api_key is None or getattr(api_key, "issued_by_id", None) is None:
        require_perm(context, permission_key)
        return None
    scopes = get_scopes(context)
    if not scopes:
        raise JsonRpcError(INVALID_PARAMS, "No accessible workspaces for this credential.")
    if len(scopes) == 1:
        require_scope_perm(scopes[0], permission_key)
        return scopes[0]
    if not any(s.effective_permissions.get(permission_key, False) for s in scopes):
        raise JsonRpcError(INVALID_PARAMS, f"Permission denied: {permission_key}")
    return None


def filter_scopes_by_perm(args: dict[str, Any], context: dict[str, Any], permission_key: str) -> list[WorkspaceScope]:
    """Return requested workspaces where the caller holds ``permission_key``."""
    if args.get("workspace_id") or args.get("workspace_slug"):
        scope = resolve_scope(args, context)
        require_scope_perm(scope, permission_key)
        return [scope]
    scopes = resolve_list_scopes(args, context)
    permitted = [s for s in scopes if s.effective_permissions.get(permission_key, False)]
    if not permitted:
        raise JsonRpcError(INVALID_PARAMS, f"Permission denied: {permission_key}")
    return permitted


def visible_media_qs_for_scopes(scopes: list[WorkspaceScope]):
    """Return workspace-scoped + org-shared MediaAssets visible to ``scopes``."""
    from apps.media_library.models import MediaAsset

    if not scopes:
        return MediaAsset.objects.none()
    ws_ids = [s.workspace.id for s in scopes]
    org_ids = {s.workspace.organization_id for s in scopes}
    return MediaAsset.objects.filter(
        Q(workspace_id__in=ws_ids) | Q(workspace__isnull=True, organization_id__in=org_ids)
    )


def parse_pagination(
    args: dict[str, Any],
    *,
    default_limit: int = 50,
    max_limit: int = 100,
) -> tuple[int, int]:
    """Parse ``(limit, offset)`` consistently across paginated MCP tools."""
    raw_limit = args.get("limit")
    if raw_limit is None:
        limit = default_limit
    elif isinstance(raw_limit, bool) or not isinstance(raw_limit, int):
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError) as exc:
            raise JsonRpcError(INVALID_PARAMS, f"limit must be an integer between 1 and {max_limit}") from exc
    else:
        limit = raw_limit
    if limit < 1 or limit > max_limit:
        raise JsonRpcError(INVALID_PARAMS, f"limit must be between 1 and {max_limit}")
    try:
        offset = decode_offset_cursor(args.get("cursor"))
    except ValueError as exc:
        raise JsonRpcError(INVALID_PARAMS, "cursor is not a valid pagination cursor") from exc
    return limit, offset


def resolve_allowed_account(
    args: dict[str, Any],
    context: dict[str, Any],
    social_account_id_str: str,
) -> tuple[SocialAccount, WorkspaceScope]:
    """Resolve an allowlisted ``SocialAccount`` + its owning ``WorkspaceScope``."""
    sa_id = parse_uuid(social_account_id_str, "social_account_id")
    candidates = resolve_candidates(args, context)
    for scope in candidates:
        if sa_id in scope.allowlisted_account_ids:
            sa = next((a for a in scope.allowlisted_accounts if a.id == sa_id), None)
            if sa is not None:
                activate_scope(context, scope)
                return sa, scope
    raise JsonRpcError(INVALID_PARAMS, "social_account_id is not in this API key's allowlist")


def visible_posts_qs_for_scopes(api_key: Any, scopes: list[WorkspaceScope]):
    """Build a strict tenant- and allowlist-scoped queryset of visible Posts."""
    if not scopes:
        return Post.objects.none()

    is_oauth = bool(getattr(api_key, "is_oauth", False))
    allow_channelless = is_oauth or (
        getattr(api_key, "account_scope", ApiKey.AccountScope.ALLOWLIST) == ApiKey.AccountScope.WORKSPACE_ONLY
    )

    children = PlatformPost.objects.filter(post_id=OuterRef("pk"))
    combined = Q()
    any_clause = False
    for scope in scopes:
        allowed_ids = list(scope.allowlisted_account_ids)
        if allowed_ids:
            ws_q = Q(workspace_id=scope.workspace.id) & (
                (Q(Exists(children)) & ~Q(Exists(children.exclude(social_account_id__in=allowed_ids))))
                | (Q(~Exists(children)) if allow_channelless else Q(pk__in=[]))
            )
            combined |= ws_q
            any_clause = True
        elif allow_channelless:
            combined |= Q(workspace_id=scope.workspace.id) & ~Q(Exists(children))
            any_clause = True

    if not any_clause:
        return Post.objects.none()
    return Post.objects.filter(combined)


def get_post_for_context(
    args: dict[str, Any], context: dict[str, Any], post_id_str: str
) -> tuple[Post, WorkspaceScope]:
    post_id = parse_uuid(post_id_str, "post_id")
    candidates = resolve_candidates(args, context)
    qs = visible_posts_qs_for_scopes(context["api_key"], candidates).prefetch_related("platform_posts__social_account")
    try:
        post = qs.get(id=post_id)
    except Post.DoesNotExist as exc:
        raise JsonRpcError(INVALID_PARAMS, "Post not found") from exc
    scope = next(s for s in candidates if s.workspace.id == post.workspace_id)
    activate_scope(context, scope)
    return post, scope


def serialize_post(post: Post, scope: WorkspaceScope) -> dict[str, Any]:
    can_view_notes = bool(scope.effective_permissions.get("create_posts", False))
    return PostResponse.from_post(post, include_internal_notes=can_view_notes).model_dump(mode="json")


def serialize_media(asset: Any) -> dict[str, Any]:
    return MediaAssetResponse.from_asset(asset, last_used_at=getattr(asset, "last_used_at", None)).model_dump(
        mode="json"
    )


def resolve_media_folder(workspace: Any, args: dict[str, Any]):
    folder_id_raw = args.get("folder_id")
    if not folder_id_raw:
        return None
    from apps.media_library.models import MediaFolder

    try:
        return MediaFolder.objects.get(
            id=parse_uuid(folder_id_raw, "folder_id"),
            organization=workspace.organization,
        )
    except MediaFolder.DoesNotExist as exc:
        raise JsonRpcError(INVALID_PARAMS, "folder_id not found in this organization") from exc


def parse_tags_list(args: dict[str, Any], field_name: str = "tags") -> list[str]:
    tags = args.get(field_name) or []
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise JsonRpcError(INVALID_PARAMS, f"{field_name} must be a list of strings")
    return [t.strip()[:50] for t in tags if t.strip()]


def workspace_slug(workspace: Any) -> str:
    return slugify(workspace.name) or str(workspace.id)[:8]


def render_board_markdown(board: Any) -> str:
    """Render a Visual Canvas Board into clean Markdown for LLM consumption."""
    items = list(
        board.items.select_related("media_asset", "target_board").order_by("position", "z_index", "created_at")
    )
    edges = list(board.edges.select_related("from_item", "to_item").order_by("created_at"))
    by_col: dict[str, list[Any]] = {}
    freeform: list[Any] = []
    unsorted: list[Any] = []
    columns: list[Any] = []

    for it in items:
        if it.is_unsorted:
            unsorted.append(it)
        elif it.kind == "column":
            columns.append(it)
        elif it.parent_column_id:
            by_col.setdefault(str(it.parent_column_id), []).append(it)
        else:
            freeform.append(it)

    lines: list[str] = [f"# {board.title}"]
    if board.description:
        lines.append(f"\n{board.description}")
    lines.append(f"\n- **Workspace:** {board.workspace.name} (`{board.workspace_id}`)")
    if board.template_key:
        lines.append(f"- **Template:** `{board.template_key}`")
    if board.idea_id:
        lines.append(f"- **Linked Idea:** `{board.idea_id}`")

    def _fmt_item(item: Any, indent: str = "") -> list[str]:
        p = item.payload_json or {}
        out: list[str] = []
        heading = item.title or item.kind.replace("_", " ").title()
        if item.kind == "note":
            out.append(f"{indent}- **Note — {heading}**")
            body = str(p.get("body") or "").strip()
            if body:
                for b_line in body.splitlines():
                    out.append(f"{indent}  {b_line}")
        elif item.kind == "checklist":
            out.append(f"{indent}- **Checklist — {heading}**")
            for c in p.get("items") or []:
                mark = "x" if c.get("done") else " "
                out.append(f"{indent}  - [{mark}] {c.get('text', '')}")
        elif item.kind == "shot_ref":
            meta = p.get("meta") or {}
            palette = ", ".join(p.get("palette") or [])
            details = [
                f"{k}: {meta.get(k)}"
                for k in ("film_source", "director_dp", "framing", "lighting", "lens", "camera_motion")
                if meta.get(k)
            ]
            out.append(f"{indent}- **Shot Ref — {heading}** (`{p.get('provider', 'custom')}`)")
            if details:
                out.append(f"{indent}  - Specs: {' | '.join(details)}")
            if palette:
                out.append(f"{indent}  - Palette: {palette}")
            if meta.get("notes"):
                out.append(f"{indent}  - Notes: {meta['notes']}")
        elif item.kind == "swatch":
            colors = [f"{c.get('name', '')} ({c.get('hex', '')})".strip() for c in p.get("colors") or []]
            out.append(f"{indent}- **Palette — {heading}:** {', '.join(colors)}")
        elif item.kind == "link":
            out.append(f"{indent}- **Link — {heading}:** {p.get('url', '')}")
        elif item.kind == "subboard":
            target_id = str(item.target_board_id or "")
            out.append(f"{indent}- **Sub-Board — {heading}** (`{target_id}`)")
        else:
            out.append(f"{indent}- **{item.kind.title()} — {heading}**")
        return out

    if columns:
        lines.append("\n## Columns")
        for col in columns:
            lines.append(f"\n### {col.title or 'Column'}")
            children = by_col.get(str(col.id), [])
            if not children:
                lines.append("_Empty column_")
            for child in children:
                lines.extend(_fmt_item(child))

    if freeform:
        lines.append("\n## Canvas Cards")
        for it in freeform:
            lines.extend(_fmt_item(it))

    if unsorted:
        lines.append("\n## Unsorted Tray")
        for it in unsorted:
            lines.extend(_fmt_item(it))

    if edges:
        lines.append("\n## Connectors")
        for edge in edges:
            src = edge.from_item.title or str(edge.from_item_id)[:8]
            dst = edge.to_item.title or str(edge.to_item_id)[:8]
            lbl = f" ({edge.label})" if edge.label else ""
            lines.append(f"- {src} -> {dst}{lbl}")

    return "\n".join(lines)
