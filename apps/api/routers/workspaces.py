"""``GET /api/v1/workspaces`` — list workspaces the caller can access."""

from __future__ import annotations

from ninja import Router

from apps.api.limits import enforce_http_rate_limits
from apps.api.middleware import log_audit_entry
from apps.api.schemas import WorkspaceScopeSummary, WorkspacesListResponse
from apps.api.scoping import get_accessible_scopes

router = Router(tags=["workspaces"])


def scope_to_summary(scope) -> WorkspaceScopeSummary:
    ws = scope.workspace
    return WorkspaceScopeSummary(
        id=ws.id,
        slug=scope.slug,
        name=ws.name,
        description=ws.description or "",
        timezone=ws.effective_timezone or "UTC",
        primary_color=ws.primary_color or "",
        secondary_color=ws.secondary_color or "",
        approval_workflow_mode=ws.approval_workflow_mode,
        role=scope.role_name,
        permissions=sorted(k for k, v in scope.effective_permissions.items() if v),
        allowlisted_account_count=len(scope.allowlisted_accounts),
        is_default=scope.is_default,
    )


@router.get("/", response=WorkspacesListResponse, summary="List workspaces accessible to this credential")
def list_workspaces(request):
    enforce_http_rate_limits(request, is_write=False)
    api_key = request.api_key
    scopes = getattr(request, "accessible_scopes", None) or get_accessible_scopes(api_key)
    log_audit_entry(request, action="workspaces.list", target_id=None, status_code=200)
    return WorkspacesListResponse(
        scope_mode=getattr(api_key, "scope_mode", "single_workspace"),
        account_scope=getattr(api_key, "account_scope", "allowlist"),
        workspaces=[scope_to_summary(s) for s in scopes],
    )
