"""``GET /api/v1/me`` — echo the caller's scope so they can self-introspect."""

from __future__ import annotations

from ninja import Router
from ninja.errors import HttpError

from apps.api.limits import enforce_http_rate_limits
from apps.api.middleware import log_audit_entry
from apps.api.routers.workspaces import scope_to_summary
from apps.api.schemas import AccountSummary, MeResponse, StorageSummary
from apps.api.scoping import get_accessible_scopes
from apps.media_library.quotas import resolve_storage_quota, used_storage_bytes

router = Router(tags=["me"])


@router.get("/", response=MeResponse, summary="Inspect the caller's scope")
def me(request):
    enforce_http_rate_limits(request, is_write=False)
    err = getattr(request, "workspace_scope_error", None)
    if err is not None:
        raise HttpError(err.status_code, err.message)

    api_key = request.api_key
    scopes = getattr(request, "accessible_scopes", None) or get_accessible_scopes(api_key)
    workspace = getattr(request, "workspace", None)

    if workspace is not None:
        accounts = [
            AccountSummary.from_social_account(sa)
            for sa in api_key.social_accounts.all()
            if sa.workspace_id == workspace.id
        ]
        organization = workspace.organization
        perms = [k for k, v in request.workspace_membership.effective_permissions.items() if v]
    else:
        accessible_ws_ids = {s.workspace.id for s in scopes}
        accounts = [
            AccountSummary.from_social_account(sa)
            for sa in api_key.social_accounts.all()
            if sa.workspace_id in accessible_ws_ids
        ]
        organization = api_key.organization
        perms = sorted({k for s in scopes for k, v in s.effective_permissions.items() if v})

    quota = resolve_storage_quota(organization)
    used = used_storage_bytes(organization)
    storage = StorageSummary(
        used_bytes=used,
        limit_bytes=quota.limit_bytes,
        remaining_bytes=max(quota.limit_bytes - used, 0),
        plan_slug=quota.plan_slug,
    )

    body = MeResponse(
        api_key_id=api_key.id,
        workspace_id=workspace.id if workspace is not None else None,
        workspace_name=workspace.name if workspace is not None else None,
        organization_id=organization.id,
        scope_mode=getattr(api_key, "scope_mode", "single_workspace"),
        account_scope=getattr(api_key, "account_scope", "allowlist"),
        permissions=perms,
        storage=storage,
        allowlisted_accounts=accounts,
        accessible_workspaces=[scope_to_summary(s) for s in scopes],
    )
    log_audit_entry(request, action="me.read", target_id=None, status_code=200)
    return body
