"""Shared multi-workspace scoping, live RBAC intersection, and tenant isolation.

Used identically by REST routers (`apps/api/`) and the MCP server (`apps/mcp/`)
so bearer credentials (`bb_studio_...` API keys and OAuth 2.1 tokens) resolve
workspaces, effective permissions, and social account allowlists from one
authoritative implementation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from django.utils.text import slugify

from apps.api_keys.models import ApiKey
from apps.members.models import WorkspaceMembership
from apps.social_accounts.models import SocialAccount


class ScopeError(Exception):
    """Raised when workspace targeting fails validation or tenant boundaries."""

    def __init__(self, message: str, *, status_code: int = 422):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class WorkspaceScope:
    """Resolved workspace access + live effective permissions for one caller."""

    workspace: Any
    membership: WorkspaceMembership
    effective_permissions: dict[str, bool]
    allowlisted_accounts: list[SocialAccount]
    is_default: bool = False

    @property
    def slug(self) -> str:
        return slugify(self.workspace.name) or str(self.workspace.id)[:8]

    @property
    def role_name(self) -> str:
        if self.membership.custom_role_id and self.membership.custom_role:
            return self.membership.custom_role.name
        return self.membership.workspace_role

    @property
    def allowlisted_account_ids(self) -> set[UUID]:
        return {sa.id for sa in self.allowlisted_accounts}


def _intersect_permissions(api_key: Any, membership: WorkspaceMembership) -> dict[str, bool]:
    """Return effective permissions for ``api_key`` inside ``membership``."""
    raw = membership.effective_permissions or {}
    if getattr(api_key, "is_oauth", False):
        return {k: bool(v) for k, v in raw.items()}

    granted = set(api_key.permissions or [])
    if not granted or getattr(api_key, "issued_by_id", None) is None:
        return {k: False for k in granted}
    issuer_perms = {k for k, v in raw.items() if v}
    effective = granted & issuer_perms
    return {k: (k in effective) for k in granted}


def get_accessible_scopes(actor: Any) -> list[WorkspaceScope]:
    """Resolve every workspace ``actor`` can currently reach, with live RBAC."""
    if actor is None:
        return []

    is_oauth = bool(getattr(actor, "is_oauth", False))
    user_id = getattr(actor, "issued_by_id", None)
    if user_id is None:
        return []

    if is_oauth:
        memberships = list(
            WorkspaceMembership.objects.select_related("workspace", "workspace__organization", "custom_role")
            .filter(user_id=user_id, workspace__is_archived=False)
            .order_by("workspace__name", "added_at")
        )
        ws_ids = [m.workspace_id for m in memberships]
        accounts_by_ws: dict[UUID, list[SocialAccount]] = {}
        if ws_ids:
            for sa in SocialAccount.objects.filter(workspace_id__in=ws_ids).order_by("platform", "account_name", "id"):
                accounts_by_ws.setdefault(sa.workspace_id, []).append(sa)
        default_ws_id = getattr(actor, "workspace_id", None)
        return [
            WorkspaceScope(
                workspace=m.workspace,
                membership=m,
                effective_permissions=_intersect_permissions(actor, m),
                allowlisted_accounts=accounts_by_ws.get(m.workspace_id, []),
                is_default=(m.workspace_id == default_ws_id),
            )
            for m in memberships
        ]

    # ApiKey path
    scope_mode = getattr(actor, "scope_mode", ApiKey.ScopeMode.SINGLE_WORKSPACE)
    org_id = getattr(actor, "organization_id", None) or (actor.workspace.organization_id if actor.workspace else None)

    if scope_mode == ApiKey.ScopeMode.SINGLE_WORKSPACE:
        if actor.workspace_id is None:
            return []
        membership = (
            WorkspaceMembership.objects.select_related("workspace", "workspace__organization", "custom_role")
            .filter(user_id=user_id, workspace_id=actor.workspace_id)
            .first()
        )
        if membership is None:
            return []
        memberships = [membership]
    elif scope_mode == ApiKey.ScopeMode.SELECTED_WORKSPACES:
        allowed_ws_ids = [
            w.id
            for w in actor.workspaces.all()
            if not w.is_archived and (org_id is None or w.organization_id == org_id)
        ]
        if not allowed_ws_ids:
            return []
        memberships = list(
            WorkspaceMembership.objects.select_related("workspace", "workspace__organization", "custom_role")
            .filter(user_id=user_id, workspace_id__in=allowed_ws_ids, workspace__is_archived=False)
            .order_by("workspace__name", "added_at")
        )
    else:  # ALL_WORKSPACES
        if org_id is None:
            return []
        memberships = list(
            WorkspaceMembership.objects.select_related("workspace", "workspace__organization", "custom_role")
            .filter(user_id=user_id, workspace__organization_id=org_id, workspace__is_archived=False)
            .order_by("workspace__name", "added_at")
        )

    if not memberships:
        return []

    accounts_by_ws = {}
    if getattr(actor, "account_scope", ApiKey.AccountScope.ALLOWLIST) != ApiKey.AccountScope.WORKSPACE_ONLY:
        for sa in actor.social_accounts.all():
            accounts_by_ws.setdefault(sa.workspace_id, []).append(sa)

    default_ws_id = actor.workspace_id if scope_mode == ApiKey.ScopeMode.SINGLE_WORKSPACE else None
    if default_ws_id is None and len(memberships) == 1:
        default_ws_id = memberships[0].workspace_id

    return [
        WorkspaceScope(
            workspace=m.workspace,
            membership=m,
            effective_permissions=_intersect_permissions(actor, m),
            allowlisted_accounts=accounts_by_ws.get(m.workspace_id, []),
            is_default=(m.workspace_id == default_ws_id),
        )
        for m in memberships
    ]


def is_multi_workspace_credential(actor: Any) -> bool:
    if actor is None:
        return False
    if getattr(actor, "is_oauth", False):
        return True
    return getattr(actor, "scope_mode", ApiKey.ScopeMode.SINGLE_WORKSPACE) != ApiKey.ScopeMode.SINGLE_WORKSPACE


def resolve_workspace_scope(
    actor: Any,
    *,
    workspace_id: str | UUID | None = None,
    workspace_slug: str | None = None,
    require_explicit_if_multi: bool = False,
    scopes: list[WorkspaceScope] | None = None,
) -> WorkspaceScope:
    """Resolve one target ``WorkspaceScope`` or raise ``ScopeError`` cleanly."""
    accessible = scopes if scopes is not None else get_accessible_scopes(actor)
    if not accessible:
        raise ScopeError("No accessible workspaces for this credential.", status_code=403)

    by_id = {s.workspace.id: s for s in accessible}

    matched_by_id: WorkspaceScope | None = None
    if workspace_id is not None and str(workspace_id).strip():
        try:
            ws_uuid = workspace_id if isinstance(workspace_id, UUID) else UUID(str(workspace_id).strip())
        except (TypeError, ValueError) as exc:
            raise ScopeError("workspace_id is not a valid UUID", status_code=422) from exc
        matched_by_id = by_id.get(ws_uuid)
        if matched_by_id is None:
            raise ScopeError("Workspace not found or not accessible to this credential.", status_code=404)

    matched_by_slug: WorkspaceScope | None = None
    if workspace_slug is not None and str(workspace_slug).strip():
        needle = str(workspace_slug).strip().lower()
        slug_matches = [s for s in accessible if s.slug == needle or s.workspace.name.strip().lower() == needle]
        if not slug_matches:
            raise ScopeError("Workspace not found or not accessible to this credential.", status_code=404)
        if len(slug_matches) > 1:
            raise ScopeError(
                f"Multiple accessible workspaces match workspace_slug {workspace_slug!r}; pass workspace_id instead.",
                status_code=422,
            )
        matched_by_slug = slug_matches[0]

    if matched_by_id is not None and matched_by_slug is not None:
        if matched_by_id.workspace.id != matched_by_slug.workspace.id:
            raise ScopeError("workspace_id and workspace_slug refer to different workspaces.", status_code=422)
        return matched_by_id
    if matched_by_id is not None:
        return matched_by_id
    if matched_by_slug is not None:
        return matched_by_slug

    # Neither workspace_id nor workspace_slug supplied — pick default when safe.
    if getattr(actor, "is_oauth", False):
        for s in accessible:
            if s.is_default:
                return s
        return accessible[0]

    if getattr(actor, "scope_mode", ApiKey.ScopeMode.SINGLE_WORKSPACE) == ApiKey.ScopeMode.SINGLE_WORKSPACE:
        return accessible[0]

    if len(accessible) == 1:
        return accessible[0]

    if require_explicit_if_multi:
        raise ScopeError(
            "Multiple workspaces are accessible to this API key; pass workspace_id or workspace_slug "
            "(call list_workspaces to inspect available workspaces).",
            status_code=422,
        )
    raise ScopeError(
        "Multiple workspaces are accessible to this credential; pass workspace_id or workspace_slug.",
        status_code=422,
    )


def resolve_candidate_scopes(
    actor: Any,
    *,
    workspace_id: str | UUID | None = None,
    workspace_slug: str | None = None,
    scopes: list[WorkspaceScope] | None = None,
) -> list[WorkspaceScope]:
    """Return either the targeted workspace scope or all accessible scopes."""
    accessible = scopes if scopes is not None else get_accessible_scopes(actor)
    if not accessible:
        raise ScopeError("No accessible workspaces for this credential.", status_code=403)
    if (workspace_id is not None and str(workspace_id).strip()) or (
        workspace_slug is not None and str(workspace_slug).strip()
    ):
        return [
            resolve_workspace_scope(
                actor,
                workspace_id=workspace_id,
                workspace_slug=workspace_slug,
                scopes=accessible,
            )
        ]
    return accessible


def require_rest_workspace(request: Any):
    """Ensure a REST request has a single resolved target Workspace (or raise HttpError)."""
    from ninja.errors import HttpError

    err = getattr(request, "workspace_scope_error", None)
    if err is not None:
        raise HttpError(err.status_code, err.message)
    workspace = getattr(request, "workspace", None)
    if workspace is None:
        raise HttpError(
            422,
            "Multiple workspaces are accessible to this API key; specify workspace_id query parameter "
            "or X-Workspace-Id header.",
        )
    return workspace
