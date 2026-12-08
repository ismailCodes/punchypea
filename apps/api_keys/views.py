"""Org-level MCP & AI Studio views (Multi-workspace API keys, Explorer & Read-Only Sandbox).

Responsibilities:
1. List and inspect all ``ApiKey`` credentials (single, selected, or all-workspaces).
2. Issue and edit keys across one, selected, or all accessible workspaces — including
   0-account ``workspace_only`` automation keys for Visual Canvas, Ideas, and Calendar.
3. Surface OAuth 2.1 discovery endpoints, 1-click MCP client configs, an interactive
   Tool/Resource/Prompt Explorer, and a CSRF-gated read-only MCP sandbox tester.
"""

from __future__ import annotations

import functools
import json
import time
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import (
    PermissionDenied,
)
from django.core.exceptions import (
    ValidationError as DjangoValidationError,
)
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from apps.api_keys import services
from apps.api_keys.models import ApiKey
from apps.mcp.prompts import PROMPT_SPECS
from apps.mcp.protocol import JsonRpcError
from apps.mcp.resources import explorer_resource_catalog, read_resource_for_context
from apps.mcp.tools import all_tools, get_tool
from apps.mcp.transport import _ToolValidationError, _validate_tool_arguments
from apps.members.models import (
    PERMISSION_KEYS,
    WorkspaceMembership,
    has_org_permission,
)
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace

_HIDDEN_FROM_ISSUANCE: set[str] = set()


class _QuerySetListShim:
    """Minimal list wrapper offering ``.all()`` for ``_SandboxActor.social_accounts``."""

    def __init__(self, items: list):
        self._items = items

    def all(self):
        return self._items


class _SandboxActor:
    """Ephemeral, read-only actor wrapper scoped strictly to the caller's live org memberships."""

    is_oauth = False
    scope_mode = ApiKey.ScopeMode.ALL_WORKSPACES
    account_scope = ApiKey.AccountScope.ALLOWLIST

    def __init__(self, *, user, organization, memberships: list[WorkspaceMembership], accounts: list[SocialAccount]):
        self.id = f"sandbox:{organization.id}:{user.id}"
        self.issued_by = user
        self.issued_by_id = user.id
        self.organization = organization
        self.organization_id = organization.id
        self.workspace = memberships[0].workspace if memberships else None
        self.workspace_id = memberships[0].workspace_id if memberships else None
        self.permissions = list(PERMISSION_KEYS)
        self.social_accounts = _QuerySetListShim(accounts)


# ---------------------------------------------------------------------------
# Authorization decorator
# ---------------------------------------------------------------------------


def _require_manage_api_keys(view_func):
    """Gate a view on the org-level ``manage_api_keys`` permission."""

    @functools.wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        org_membership = getattr(request, "org_membership", None)
        if not has_org_permission(org_membership, "manage_api_keys"):
            raise PermissionDenied("You need the manage_api_keys org permission to use this page.")
        return view_func(request, *args, **kwargs)

    return login_required(_wrapped)


# ---------------------------------------------------------------------------
# Studio metadata & Explorer helpers
# ---------------------------------------------------------------------------


def _studio_catalog_context(request, org, org_workspaces: list[Workspace]) -> dict[str, Any]:
    tools_list = all_tools()
    categories: list[dict[str, Any]] = []
    by_cat: dict[str, list[dict[str, Any]]] = {}
    category_labels = {
        "workspaces": "Workspaces & Cross-Workspace",
        "boards": "Visual Canvas (Boards)",
        "shots": "Shot Inspiration & Clipper",
        "ideas": "Ideas Kanban",
        "publishing": "Posts & Publishing",
        "accounts": "Social Accounts",
        "media": "Media Library",
        "calendar": "Calendar & Queues",
        "approvals": "Approvals & Comments",
        "analytics": "Analytics",
        "inbox": "Unified Inbox",
        "intelligence": "YouTube Intelligence",
        "general": "General",
    }

    serialized_tools: list[dict[str, Any]] = []
    read_only_tools: list[dict[str, Any]] = []
    for t in tools_list:
        item = {
            "name": t.name,
            "title": t.title or t.name.replace("_", " ").title(),
            "category": t.category,
            "category_label": category_labels.get(t.category, t.category.title()),
            "description": t.description,
            "read_only": t.read_only,
            "destructive": t.destructive,
            "idempotent": t.idempotent,
            "open_world": t.open_world,
            "required_permissions": list(t.required_permissions),
            "example_prompt": t.example_prompt,
            "input_schema": t.input_schema,
        }
        serialized_tools.append(item)
        by_cat.setdefault(t.category, []).append(item)
        if t.read_only:
            read_only_tools.append(item)

    ordered_cats = [
        "workspaces",
        "boards",
        "shots",
        "ideas",
        "publishing",
        "accounts",
        "media",
        "calendar",
        "approvals",
        "analytics",
        "inbox",
        "intelligence",
        "general",
    ]
    for cat in ordered_cats:
        if cat in by_cat:
            categories.append(
                {
                    "slug": cat,
                    "label": category_labels.get(cat, cat.title()),
                    "count": len(by_cat[cat]),
                    "tools": by_cat[cat],
                }
            )

    res_catalog = explorer_resource_catalog()
    prompts_data = [
        {
            "name": p.name,
            "description": p.description,
            "arguments": [dict(a) for a in p.arguments],
        }
        for p in PROMPT_SPECS
    ]

    mcp_url = request.build_absolute_uri("/api/v1/mcp/")
    oauth_resource_url = request.build_absolute_uri("/.well-known/oauth-protected-resource")
    oauth_server_url = request.build_absolute_uri("/.well-known/oauth-authorization-server")
    rest_base_url = request.build_absolute_uri("/api/v1/")

    zero_acc_count = sum(1 for w in org_workspaces if getattr(w, "_connected_count", 0) == 0)

    return {
        "mcp_url": mcp_url,
        "oauth_resource_url": oauth_resource_url,
        "oauth_server_url": oauth_server_url,
        "rest_base_url": rest_base_url,
        "tool_count": len(serialized_tools),
        "read_tool_count": len(read_only_tools),
        "write_tool_count": len(serialized_tools) - len(read_only_tools),
        "resource_count": len(res_catalog["static"]),
        "template_count": len(res_catalog["templates"]),
        "prompt_count": len(prompts_data),
        "workspace_count": len(org_workspaces),
        "zero_account_workspaces": zero_acc_count,
        "categories": categories,
        "resources": res_catalog,
        "prompts": prompts_data,
        "studio_payload": {
            "mcpUrl": mcp_url,
            "oauthServerUrl": oauth_server_url,
            "restBaseUrl": rest_base_url,
            "orgName": org.name,
            "tools": serialized_tools,
            "readOnlyTools": [
                {
                    "name": t["name"],
                    "title": t["title"],
                    "category": t["category_label"],
                    "input_schema": t["input_schema"],
                }
                for t in read_only_tools
            ],
            "resources": res_catalog["static"],
            "resourceTemplates": res_catalog["templates"],
            "prompts": prompts_data,
        },
    }


# ---------------------------------------------------------------------------
# List
# ---------------------------------------------------------------------------


@_require_manage_api_keys
def list_keys(request):
    """Render MCP & AI Studio (API keys, OAuth 2.1, client configs, explorer, sandbox)."""
    org = request.org
    show_all = request.GET.get("show") == "all"
    qs = (
        ApiKey.objects.filter(organization=org)
        .select_related("organization", "workspace", "issued_by")
        .prefetch_related("workspaces", "social_accounts__workspace")
        .order_by("-created_at")
    )
    if not show_all:
        qs = qs.filter(revoked_at__isnull=True)

    org_workspaces = list(Workspace.objects.filter(organization=org, is_archived=False).order_by("name"))
    connected_accounts = list(
        SocialAccount.objects.select_related("workspace")
        .filter(workspace__in=org_workspaces, connection_status=SocialAccount.ConnectionStatus.CONNECTED)
        .order_by("workspace__name", "platform", "account_name")
    )
    accounts_by_ws: dict = {}
    for sa in connected_accounts:
        accounts_by_ws.setdefault(sa.workspace_id, []).append(sa)
    for ws in org_workspaces:
        ws._connected_count = len(accounts_by_ws.get(ws.id, []))

    memo: dict = {"grantable": {}, "accounts": dict(accounts_by_ws), "org_workspaces": org_workspaces}
    rows = [_row_context(k, user=request.user, memo=memo) for k in qs]
    revoked_count = ApiKey.objects.filter(organization=org, revoked_at__isnull=False).count()

    reveal_token = request.session.pop("reveal_token", None)
    reveal_key_name = request.session.pop("reveal_key_name", None)
    reveal_scope_summary = request.session.pop("reveal_scope_summary", None)

    studio = _studio_catalog_context(request, org, org_workspaces)

    context = {
        "settings_active": "api_keys",
        "rows": rows,
        "show_all": show_all,
        "revoked_count": revoked_count,
        "issuance": {
            "workspaces": org_workspaces,
            "scope_modes": ApiKey.ScopeMode.choices,
            "account_scopes": ApiKey.AccountScope.choices,
        },
        "reveal_token": reveal_token,
        "reveal_key_name": reveal_key_name,
        "reveal_scope_summary": reveal_scope_summary,
        "studio": studio,
        "studio_payload": studio["studio_payload"],
    }
    return render(request, "api_keys/list.html", context)


def _row_context(api_key: ApiKey, *, user, memo: dict) -> dict:
    """Adapt an ``ApiKey`` row into the dict the list & edit modal templates expect."""
    if api_key.revoked_at is not None:
        status = "revoked"
    elif api_key.expires_at and api_key.expires_at <= timezone.now():
        status = "expired"
    else:
        status = "active"

    on_key_accounts = list(api_key.social_accounts.all())
    scoped_workspaces = list(api_key.workspaces.filter(is_archived=False).order_by("name"))
    org_workspaces: list[Workspace] = memo.get("org_workspaces") or list(
        Workspace.objects.filter(organization_id=api_key.organization_id, is_archived=False).order_by("name")
    )

    if api_key.scope_mode == ApiKey.ScopeMode.SINGLE_WORKSPACE:
        scope_badge = "Single workspace"
        scope_label = api_key.workspace.name if api_key.workspace else "No workspace"
        candidate_workspaces = [api_key.workspace] if api_key.workspace else []
    elif api_key.scope_mode == ApiKey.ScopeMode.SELECTED_WORKSPACES:
        scope_badge = f"{len(scoped_workspaces)} workspaces"
        scope_label = ", ".join(w.name for w in scoped_workspaces) or "0 workspaces"
        candidate_workspaces = scoped_workspaces
    else:
        scope_badge = "All workspaces"
        scope_label = f"All accessible ({api_key.organization.name})"
        candidate_workspaces = org_workspaces

    editable_permissions: list[tuple[str, str, bool]] = []
    locked_permissions: list[str] = []
    editable_accounts: list[tuple] = []
    editable_workspaces: list[tuple] = []

    if status == "active":
        grantable = _grantable_permissions_multi(user, candidate_workspaces, memo=memo, include_hidden=True)
        connected: list[SocialAccount] = []
        for ws in candidate_workspaces:
            ws_acc = memo["accounts"].get(ws.id)
            if ws_acc is None:
                ws_acc = list(
                    SocialAccount.objects.select_related("workspace")
                    .filter(
                        workspace=ws,
                        connection_status=SocialAccount.ConnectionStatus.CONNECTED,
                    )
                    .order_by("platform", "account_name")
                )
                memo["accounts"][ws.id] = ws_acc
            connected.extend(ws_acc)

        current = set(api_key.permissions or [])
        grantable_keys = {k for k, _ in grantable}
        editable_permissions = [(perm_key, label, perm_key in current) for perm_key, label in grantable]
        locked_permissions = sorted(current - grantable_keys)

        on_key_ids = {a.id for a in on_key_accounts}
        connected_ids = {sa.id for sa in connected}
        editable_accounts = [(sa, sa.id in on_key_ids) for sa in connected]
        for sa in on_key_accounts:
            if sa.id not in connected_ids:
                editable_accounts.append((sa, True))

        selected_ws_ids = {w.id for w in scoped_workspaces}
        editable_workspaces = [(w, w.id in selected_ws_ids) for w in org_workspaces]

    return {
        "id": api_key.id,
        "name": api_key.name,
        "scope_mode": api_key.scope_mode,
        "scope_badge": scope_badge,
        "account_scope": api_key.account_scope,
        "workspace_name": scope_label,
        "accounts": on_key_accounts,
        "permissions": list(api_key.permissions or []),
        "last_used_at": api_key.last_used_at,
        "issued_by": api_key.issued_by,
        "created_at": api_key.created_at,
        "expires_at": api_key.expires_at,
        "status": status,
        "editable_permissions": editable_permissions,
        "locked_permissions": locked_permissions,
        "editable_accounts": editable_accounts,
        "editable_workspaces": editable_workspaces,
    }


# ---------------------------------------------------------------------------
# HTMX partial — scope / workspace → accounts + permissions
# ---------------------------------------------------------------------------


@_require_manage_api_keys
def workspace_options_partial(request):
    """Return social-account checkboxes and grantable permissions for chosen scope."""
    scope_mode = (request.GET.get("scope_mode") or ApiKey.ScopeMode.SINGLE_WORKSPACE).strip()
    if scope_mode not in ApiKey.ScopeMode.values:
        scope_mode = ApiKey.ScopeMode.SINGLE_WORKSPACE

    workspaces: list[Workspace] = []
    if scope_mode == ApiKey.ScopeMode.SINGLE_WORKSPACE:
        workspace_id = request.GET.get("workspace_id")
        if not workspace_id:
            return HttpResponse("")
        try:
            ws = Workspace.objects.get(id=workspace_id, organization=request.org)
        except (Workspace.DoesNotExist, ValueError, DjangoValidationError):
            return HttpResponse("")
        workspaces = [ws]
    elif scope_mode == ApiKey.ScopeMode.SELECTED_WORKSPACES:
        ws_ids = [w for w in request.GET.getlist("workspace_ids") if w]
        if ws_ids:
            try:
                workspaces = list(
                    Workspace.objects.filter(id__in=ws_ids, organization=request.org, is_archived=False).order_by(
                        "name"
                    )
                )
            except (ValueError, DjangoValidationError):
                return HttpResponse("")
        if not workspaces:
            return render(
                request,
                "api_keys/_workspace_options.html",
                {
                    "scope_mode": scope_mode,
                    "awaiting_selection": True,
                    "workspaces": [],
                    "accounts": [],
                    "grantable_permissions": [],
                },
            )
    else:  # ALL_WORKSPACES
        member_ws_ids = WorkspaceMembership.objects.filter(
            user=request.user,
            workspace__organization=request.org,
            workspace__is_archived=False,
        ).values_list("workspace_id", flat=True)
        workspaces = list(
            Workspace.objects.filter(id__in=member_ws_ids, organization=request.org, is_archived=False).order_by("name")
        )

    accounts = list(
        SocialAccount.objects.select_related("workspace")
        .filter(
            workspace__in=workspaces,
            connection_status=SocialAccount.ConnectionStatus.CONNECTED,
        )
        .order_by("workspace__name", "platform", "account_name")
    )
    grantable = _grantable_permissions_multi(request.user, workspaces)

    context = {
        "workspace": workspaces[0] if len(workspaces) == 1 else None,
        "workspaces": workspaces,
        "scope_mode": scope_mode,
        "awaiting_selection": False,
        "accounts": accounts,
        "grantable_permissions": grantable,
        "default_account_scope": (
            ApiKey.AccountScope.WORKSPACE_ONLY
            if (scope_mode != ApiKey.ScopeMode.SINGLE_WORKSPACE or not accounts)
            else ApiKey.AccountScope.ALLOWLIST
        ),
    }
    return render(request, "api_keys/_workspace_options.html", context)


def _grantable_permissions(user, workspace, *, include_hidden: bool = False) -> list[tuple[str, str]]:
    """Return ``[(perm_key, label), ...]`` the user can grant in ``workspace``."""
    try:
        membership = WorkspaceMembership.objects.select_related("custom_role").get(user=user, workspace=workspace)
    except WorkspaceMembership.DoesNotExist:
        return []
    held = {k for k, v in membership.effective_permissions.items() if v}
    return [
        (k, k.replace("_", " ").capitalize())
        for k in PERMISSION_KEYS
        if k in held and (include_hidden or k not in _HIDDEN_FROM_ISSUANCE)
    ]


def _grantable_permissions_multi(
    user,
    workspaces: list[Workspace],
    *,
    memo: dict | None = None,
    include_hidden: bool = False,
) -> list[tuple[str, str]]:
    """Compute union of grantable permissions ``user`` holds across ``workspaces``."""
    if not workspaces:
        return []
    if len(workspaces) == 1 and memo is not None and workspaces[0].id in memo.get("grantable", {}):
        return memo["grantable"][workspaces[0].id]

    held_union: set[str] = set()
    memberships = {
        m.workspace_id: m
        for m in WorkspaceMembership.objects.select_related("custom_role").filter(user=user, workspace__in=workspaces)
    }
    for ws in workspaces:
        m = memberships.get(ws.id)
        if m:
            held_union |= {k for k, v in m.effective_permissions.items() if v}

    result = [
        (k, k.replace("_", " ").capitalize())
        for k in PERMISSION_KEYS
        if k in held_union and (include_hidden or k not in _HIDDEN_FROM_ISSUANCE)
    ]
    if len(workspaces) == 1 and memo is not None:
        memo.setdefault("grantable", {})[workspaces[0].id] = result
    return result


# ---------------------------------------------------------------------------
# Issue
# ---------------------------------------------------------------------------


def _parse_expires_at(expires_at_str: str):
    if not expires_at_str:
        return None, None

    from datetime import datetime, time

    from django.utils.dateparse import parse_date, parse_datetime

    try:
        dt = parse_datetime(expires_at_str)
        date_only = parse_date(expires_at_str)
    except ValueError:
        return None, "Could not parse expires_at."

    if dt is None and date_only is None:
        return None, "Could not parse expires_at."

    if date_only is not None:
        dt = datetime.combine(date_only, time.max)

    assert dt is not None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return dt, None


def _resolve_account_allowlist(account_ids, workspaces) -> tuple[list, str | None]:
    """Resolve posted ``social_account_ids`` against single Workspace or list of Workspaces."""
    if isinstance(workspaces, Workspace):
        ws_list = [workspaces]
        err_msg = "Some selected accounts do not belong to that workspace."
    else:
        ws_list = list(workspaces)
        err_msg = "Some selected accounts do not belong to the selected workspace scope."
    try:
        accounts = list(SocialAccount.objects.filter(id__in=account_ids, workspace__in=ws_list))
    except (ValueError, DjangoValidationError):
        return [], err_msg
    if len(accounts) != len(set(account_ids)):
        return accounts, err_msg
    return accounts, None


@_require_manage_api_keys
@require_http_methods(["POST"])
def issue_key(request):
    """Issue a new single- or multi-workspace API key with PRG reveal modal."""
    name = (request.POST.get("name") or "").strip()
    scope_mode = (request.POST.get("scope_mode") or ApiKey.ScopeMode.SINGLE_WORKSPACE).strip()
    account_scope = (request.POST.get("account_scope") or ApiKey.AccountScope.ALLOWLIST).strip()
    workspace_id = request.POST.get("workspace_id") or ""
    workspace_ids = [w for w in request.POST.getlist("workspace_ids") if w]
    account_ids = request.POST.getlist("social_account_ids")
    permission_keys = request.POST.getlist("permissions")
    expires_at_str = (request.POST.get("expires_at") or "").strip()

    errors: list[str] = []
    if not name:
        errors.append("Name is required.")
    if scope_mode not in ApiKey.ScopeMode.values:
        errors.append("Unsupported scope mode.")
    if account_scope not in ApiKey.AccountScope.values:
        errors.append("Unsupported account access mode.")

    workspace = None
    selected_workspaces: list[Workspace] = []
    candidate_workspaces: list[Workspace] = []

    if scope_mode == ApiKey.ScopeMode.SINGLE_WORKSPACE:
        if not workspace_id:
            errors.append("Workspace is required.")
        elif not errors:
            try:
                workspace = Workspace.objects.get(id=workspace_id, organization=request.org)
                candidate_workspaces = [workspace]
            except (Workspace.DoesNotExist, ValueError, DjangoValidationError):
                errors.append("Selected workspace is not in this organisation.")
    elif scope_mode == ApiKey.ScopeMode.SELECTED_WORKSPACES:
        if not workspace_ids:
            errors.append("Select at least one workspace.")
        elif not errors:
            try:
                selected_workspaces = list(
                    Workspace.objects.filter(id__in=workspace_ids, organization=request.org, is_archived=False)
                )
            except (ValueError, DjangoValidationError):
                errors.append("Some selected workspaces do not belong to this organisation.")
            if not errors and len(selected_workspaces) != len(set(workspace_ids)):
                errors.append("Some selected workspaces do not belong to this organisation.")
            candidate_workspaces = selected_workspaces
    elif scope_mode == ApiKey.ScopeMode.ALL_WORKSPACES:
        member_ws_ids = WorkspaceMembership.objects.filter(
            user=request.user,
            workspace__organization=request.org,
            workspace__is_archived=False,
        ).values_list("workspace_id", flat=True)
        candidate_workspaces = list(
            Workspace.objects.filter(id__in=member_ws_ids, organization=request.org, is_archived=False)
        )
        if not candidate_workspaces:
            errors.append("You have no active workspace memberships in this organisation.")

    accounts: list[SocialAccount] = []
    if account_scope == ApiKey.AccountScope.ALLOWLIST:
        if not account_ids:
            errors.append("Select at least one connected account.")
        elif candidate_workspaces:
            target = workspace if scope_mode == ApiKey.ScopeMode.SINGLE_WORKSPACE else candidate_workspaces
            accounts, acct_err = _resolve_account_allowlist(account_ids, target)
            if acct_err:
                errors.append(acct_err)
    elif account_scope == ApiKey.AccountScope.WORKSPACE_ONLY:
        accounts = []

    expires_at, exp_err = _parse_expires_at(expires_at_str)
    if exp_err:
        errors.append(exp_err)

    if errors:
        for e in errors:
            messages.error(request, e)
        return redirect("api_keys:list")

    try:
        issued = services.issue_api_key(
            organization=request.org,
            workspace=workspace,
            workspaces=selected_workspaces,
            scope_mode=scope_mode,
            account_scope=account_scope,
            social_accounts=accounts,
            issued_by=request.user,
            name=name,
            permissions=permission_keys,
            expires_at=expires_at,
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("api_keys:list")

    request.session["reveal_token"] = issued.plaintext_token
    request.session["reveal_key_name"] = issued.api_key.name
    if scope_mode == ApiKey.ScopeMode.ALL_WORKSPACES:
        summary = f"All accessible workspaces ({request.org.name})"
    elif scope_mode == ApiKey.ScopeMode.SELECTED_WORKSPACES:
        summary = f"{len(selected_workspaces)} selected workspace(s)"
    else:
        summary = workspace.name if workspace else request.org.name
    if account_scope == ApiKey.AccountScope.WORKSPACE_ONLY:
        summary += " · workspace data only"
    request.session["reveal_scope_summary"] = summary
    return redirect("api_keys:list")


# ---------------------------------------------------------------------------
# Revoke & Edit
# ---------------------------------------------------------------------------


@_require_manage_api_keys
@require_http_methods(["POST"])
def revoke_key(request, key_id):
    """Soft-revoke a key in ``request.org``."""
    key = get_object_or_404(
        ApiKey.objects.select_related("organization", "workspace", "workspace__organization"),
        id=key_id,
    )
    if key.organization_id != request.org.id:
        raise Http404()
    if key.revoked_at is None:
        services.revoke_api_key(key)
        messages.success(request, f"Revoked key “{key.name}”.")
    else:
        messages.info(request, f"Key “{key.name}” was already revoked.")
    return redirect("api_keys:list")


@_require_manage_api_keys
@require_http_methods(["POST"])
def edit_key(request, key_id):
    """Update an existing key's workspace scope, account access, permissions, and expiry."""
    key = get_object_or_404(
        ApiKey.objects.select_related("organization", "workspace", "workspace__organization").prefetch_related(
            "workspaces"
        ),
        id=key_id,
    )
    if key.organization_id != request.org.id:
        raise Http404()

    if not key.is_active:
        messages.info(request, f"Key “{key.name}” is not active; it can't be edited.")
        return redirect("api_keys:list")

    account_scope = (request.POST.get("account_scope") or key.account_scope).strip()
    if account_scope not in ApiKey.AccountScope.values:
        account_scope = key.account_scope
    account_ids = request.POST.getlist("social_account_ids")
    permission_keys = request.POST.getlist("permissions")
    expires_at, exp_err = _parse_expires_at((request.POST.get("expires_at") or "").strip())

    errors: list[str] = []
    updated_workspaces = None
    if key.scope_mode == ApiKey.ScopeMode.SELECTED_WORKSPACES and "workspace_ids" in request.POST:
        ws_ids = [w for w in request.POST.getlist("workspace_ids") if w]
        if not ws_ids:
            errors.append("Select at least one workspace.")
        else:
            try:
                updated_workspaces = list(
                    Workspace.objects.filter(id__in=ws_ids, organization=request.org, is_archived=False)
                )
            except (ValueError, DjangoValidationError):
                errors.append("Some selected workspaces do not belong to this organisation.")
            if not errors and len(updated_workspaces) != len(set(ws_ids)):
                errors.append("Some selected workspaces do not belong to this organisation.")

    if key.scope_mode == ApiKey.ScopeMode.SINGLE_WORKSPACE:
        target_ws: Any = key.workspace
    elif updated_workspaces is not None:
        target_ws = updated_workspaces
    elif key.scope_mode == ApiKey.ScopeMode.SELECTED_WORKSPACES:
        target_ws = list(key.workspaces.filter(is_archived=False))
    else:
        target_ws = list(Workspace.objects.filter(organization=request.org, is_archived=False))

    accounts: list[SocialAccount] = []
    if account_scope == ApiKey.AccountScope.ALLOWLIST:
        if not account_ids:
            errors.append("Select at least one connected account.")
        else:
            accounts, acct_err = _resolve_account_allowlist(account_ids, target_ws)
            if acct_err:
                errors.append(acct_err)
    if exp_err:
        errors.append(exp_err)

    if errors:
        for e in errors:
            messages.error(request, e)
        return redirect("api_keys:list")

    try:
        services.update_api_key(
            key,
            editor=request.user,
            permissions=permission_keys,
            social_accounts=accounts,
            expires_at=expires_at,
            workspaces=updated_workspaces,
            account_scope=account_scope,
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("api_keys:list")

    messages.success(request, f"Updated “{key.name}”.")
    return redirect("api_keys:list")


# ---------------------------------------------------------------------------
# Live Read-Only MCP Sandbox (admin-only, strict read_only enforcement)
# ---------------------------------------------------------------------------


@_require_manage_api_keys
@require_http_methods(["POST"])
def sandbox_execute(request):
    """Execute one strictly read-only MCP tool or resource read on behalf of the org admin."""
    try:
        body = json.loads((request.body or b"{}").decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({"ok": False, "error": "Invalid JSON body."}, status=400)
    if not isinstance(body, dict):
        return JsonResponse({"ok": False, "error": "Request body must be a JSON object."}, status=400)

    mode = str(body.get("mode") or "tool").strip()
    memberships = list(
        WorkspaceMembership.objects.select_related("workspace", "workspace__organization", "custom_role")
        .filter(user=request.user, workspace__organization=request.org, workspace__is_archived=False)
        .order_by("workspace__name")
    )
    if not memberships:
        return JsonResponse(
            {"ok": False, "error": "No active workspace memberships found in this organization."},
            status=403,
        )

    ws_ids = [m.workspace_id for m in memberships]
    accounts = list(
        SocialAccount.objects.filter(
            workspace_id__in=ws_ids,
            connection_status=SocialAccount.ConnectionStatus.CONNECTED,
        ).order_by("platform", "account_name")
    )
    actor = _SandboxActor(
        user=request.user,
        organization=request.org,
        memberships=memberships,
        accounts=accounts,
    )
    context: dict[str, Any] = {
        "api_key": actor,
        "membership": memberships[0],
        "request": request,
    }

    t0 = time.monotonic()
    try:
        if mode == "resource":
            uri = body.get("resource_uri")
            result = read_resource_for_context(uri, context)
            text_out = result["contents"][0]["text"]
            mime_type = result["contents"][0].get("mimeType", "application/json")
            try:
                parsed = json.loads(text_out) if mime_type == "application/json" else text_out
            except json.JSONDecodeError:
                parsed = text_out
            return JsonResponse(
                {
                    "ok": True,
                    "mode": "resource",
                    "uri": uri,
                    "mime_type": mime_type,
                    "elapsed_ms": int((time.monotonic() - t0) * 1000),
                    "result": parsed,
                }
            )

        tool_name = str(body.get("tool_name") or "").strip()
        tool = get_tool(tool_name)
        if tool is None:
            return JsonResponse({"ok": False, "error": f"Unknown MCP tool: {tool_name}"}, status=404)
        if not tool.read_only:
            return JsonResponse(
                {
                    "ok": False,
                    "error": f"Sandbox strictly restricts execution to read-only tools ({tool_name} is mutating).",
                },
                status=403,
            )

        arguments = body.get("arguments") or {}
        if not isinstance(arguments, dict):
            return JsonResponse({"ok": False, "error": "arguments must be a JSON object."}, status=422)
        try:
            _validate_tool_arguments(tool.input_schema, arguments)
        except _ToolValidationError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=422)

        raw = tool.handler(arguments, context)
        text = raw.get("content", [{}])[0].get("text", "")
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = text
        return JsonResponse(
            {
                "ok": True,
                "mode": "tool",
                "tool": tool.name,
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
                "result": parsed,
            }
        )
    except JsonRpcError as exc:
        return JsonResponse({"ok": False, "error": exc.message}, status=422)
