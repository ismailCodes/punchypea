"""URL patterns for workspace-level Workflows Hub, Audio Radar, Video Analysis, and Settings."""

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
    path(
        "workspace/<uuid:workspace_id>/automations/",
        views.workflows_hub,
        name="hub",
    ),
    path(
        "workspace/<uuid:workspace_id>/automations/extract-angles/",
        views.extract_shot_angles_view,
        name="extract_shot_angles",
    ),
    path(
        "workspace/<uuid:workspace_id>/automations/analyze-pacing/",
        views.analyze_pacing_view,
        name="analyze_pacing",
    ),
    path(
        "workspace/<uuid:workspace_id>/audio/",
        views.trending_audio_radar,
        name="trending_audio",
    ),
    path(
        "workspace/<uuid:workspace_id>/audio/scan/",
        views.trending_audio_scan,
        name="trending_audio_scan",
    ),
    path(
        "workspace/<uuid:workspace_id>/audio/<uuid:track_id>/status/",
        views.trending_audio_status,
        name="trending_audio_status",
    ),
]
