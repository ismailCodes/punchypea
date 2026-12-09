"""Workspace-level Workflows & Automations views."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from apps.automations.models import AutomationRun
from apps.automations.settings import build_workflows_settings_context, save_workflow_settings
from apps.members.models import WorkspaceMembership
from apps.workspaces.models import Workspace


def _get_workspace_and_role(request: HttpRequest, workspace_id) -> tuple[Workspace, bool]:
    try:
        workspace = Workspace.objects.select_related("organization").get(id=workspace_id)
    except Workspace.DoesNotExist:
        raise Http404 from None

    if not request.user.is_authenticated:
        raise Http404
    membership = WorkspaceMembership.objects.filter(user=request.user, workspace=workspace).first()
    if not membership:
        raise Http404

    is_owner_or_manager = membership.workspace_role in (
        WorkspaceMembership.WorkspaceRole.OWNER,
        WorkspaceMembership.WorkspaceRole.MANAGER,
    )
    return workspace, is_owner_or_manager


@login_required
@require_http_methods(["GET", "POST"])
def workspace_workflows_settings(request: HttpRequest, workspace_id) -> HttpResponse:
    """Configure workspace-level native workflow preferences and inspect recent runs."""
    workspace, is_owner_or_manager = _get_workspace_and_role(request, workspace_id)

    if request.method == "POST":
        if not is_owner_or_manager:
            raise PermissionDenied("Only workspace owners or managers can update workflow settings.")
        save_workflow_settings(workspace, request.POST)
        messages.success(request, "Workflows & Automations settings updated.")
        next_target = request.POST.get("redirect_to")
        if next_target == "general":
            return redirect("workspaces:settings", workspace_id=workspace.id)
        return redirect("automations:workspace_settings", workspace_id=workspace.id)

    recent_runs = AutomationRun.objects.for_workspace(workspace.id).order_by("-created_at")[:25]
    ctx = build_workflows_settings_context(workspace, request.user)
    ctx.update(
        {
            "workspace": workspace,
            "settings_active": "workflows",
            "is_owner_or_manager": is_owner_or_manager,
            "recent_runs": recent_runs,
        }
    )
    return render(request, "automations/workspace_settings.html", ctx)
