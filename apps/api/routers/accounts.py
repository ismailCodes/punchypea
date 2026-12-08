"""``GET /api/v1/accounts`` — list the connected accounts this key may target."""

from __future__ import annotations

from ninja import Router
from ninja.errors import HttpError

from apps.api.limits import enforce_http_rate_limits
from apps.api.middleware import log_audit_entry
from apps.api.schemas import AccountsListResponse, AccountSummary
from apps.api.scoping import get_accessible_scopes

router = Router(tags=["accounts"])


@router.get(
    "/",
    response=AccountsListResponse,
    summary="List the SocialAccounts this API key is allowed to act on",
)
def list_accounts(request):
    enforce_http_rate_limits(request, is_write=False)
    err = getattr(request, "workspace_scope_error", None)
    if err is not None:
        raise HttpError(err.status_code, err.message)

    api_key = request.api_key
    workspace = getattr(request, "workspace", None)
    if workspace is not None:
        accounts = [
            AccountSummary.from_social_account(sa)
            for sa in api_key.social_accounts.all()
            if sa.workspace_id == workspace.id
        ]
    else:
        scopes = getattr(request, "accessible_scopes", None) or get_accessible_scopes(api_key)
        allowed_ws_ids = {s.workspace.id for s in scopes}
        accounts = [
            AccountSummary.from_social_account(sa)
            for sa in api_key.social_accounts.all()
            if sa.workspace_id in allowed_ws_ids
        ]

    log_audit_entry(request, action="accounts.list", target_id=None, status_code=200)
    return AccountsListResponse(accounts=accounts)
