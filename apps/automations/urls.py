"""URL patterns for workspace-level Workflows & Automations."""

from __future__ import annotations

from django.urls import path

from . import views

app_name = "automations"

urlpatterns = [
    path(
        "workspaces/<uuid:workspace_id>/settings/workflows/",
        views.workspace_workflows_settings,
        name="workspace_settings",
    ),
]
