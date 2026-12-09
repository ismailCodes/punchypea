"""Workspace-level workflow setting helpers backed by WorkspaceSetting."""

from __future__ import annotations

from typing import Any

from django.urls import reverse

from apps.composer.models import Feed
from apps.credentials.gates import get_feature_gate
from apps.settings_manager.helpers import get_setting
from apps.settings_manager.models import WorkspaceSetting

WORKFLOW_DEFAULTS: dict[str, Any] = {
    "workflows.idea_refs.auto_enabled": False,
    "workflows.idea_refs.settle_minutes": 60,
    "workflows.discovery.enabled": False,
    "workflows.discovery.niche_queries": [],
    "workflows.discovery.target_group_name": "Suggested",
    "workflows.weekly_digest.enabled": False,
    "workflows.weekly_digest.include_ai": True,
}


def get_workflow_settings(workspace: Any) -> dict[str, Any]:
    """Return resolved workflow preferences for ``workspace``."""
    ws_id = workspace.id
    org_id = workspace.organization_id

    def _read(key: str) -> Any:
        return get_setting(ws_id, key, workspace_org_id=org_id, default=WORKFLOW_DEFAULTS[key])

    settle_raw = _read("workflows.idea_refs.settle_minutes")
    try:
        settle_minutes = max(5, min(1440, int(settle_raw)))
    except (TypeError, ValueError):
        settle_minutes = 60

    queries_raw = _read("workflows.discovery.niche_queries")
    if isinstance(queries_raw, str):
        niche_queries = [q.strip() for q in queries_raw.split(",") if q.strip()]
    elif isinstance(queries_raw, list):
        niche_queries = [str(q).strip() for q in queries_raw if str(q).strip()]
    else:
        niche_queries = []

    target_group = str(_read("workflows.discovery.target_group_name") or "").strip() or "Suggested"

    return {
        "idea_refs_auto_enabled": bool(_read("workflows.idea_refs.auto_enabled")),
        "idea_refs_settle_minutes": settle_minutes,
        "discovery_enabled": bool(_read("workflows.discovery.enabled")),
        "discovery_niche_queries": niche_queries,
        "discovery_niche_queries_text": ", ".join(niche_queries),
        "discovery_target_group_name": target_group,
        "weekly_digest_enabled": bool(_read("workflows.weekly_digest.enabled")),
        "weekly_digest_include_ai": bool(_read("workflows.weekly_digest.include_ai")),
    }


def _upsert_workspace_setting(workspace: Any, key: str, value: Any) -> None:
    WorkspaceSetting.objects.update_or_create(
        workspace=workspace,
        key=key,
        defaults={"value": value},
    )


def save_workflow_settings(workspace: Any, post_data: Any) -> dict[str, Any]:
    """Persist workflow preferences submitted from workspace settings forms."""
    org = workspace.organization
    refs_gate = get_feature_gate(org, "idea_reference_lookup")
    has_feeds = Feed.objects.for_workspace(workspace.id).exists()
    discovery_gate = get_feature_gate(org, "weekly_idea_discovery", has_free_fallback=has_feeds)
    ai_gate = get_feature_gate(org, "weekly_analytics_ai")

    idea_refs_auto = bool(post_data.get("idea_refs_auto_enabled")) and refs_gate["allowed"]
    try:
        settle_minutes = max(5, min(1440, int(post_data.get("idea_refs_settle_minutes") or 60)))
    except (TypeError, ValueError):
        settle_minutes = 60

    discovery_can_enable = discovery_gate["allowed"] or discovery_gate["fallback_active"]
    discovery_enabled = bool(post_data.get("discovery_enabled")) and discovery_can_enable

    raw_queries = str(post_data.get("discovery_niche_queries") or "")
    niche_queries = [q.strip()[:80] for q in raw_queries.split(",") if q.strip()][:10]
    target_group = str(post_data.get("discovery_target_group_name") or "").strip()[:100] or "Suggested"

    weekly_digest_enabled = bool(post_data.get("weekly_digest_enabled"))
    weekly_digest_include_ai = bool(post_data.get("weekly_digest_include_ai")) and ai_gate["allowed"]

    _upsert_workspace_setting(workspace, "workflows.idea_refs.auto_enabled", idea_refs_auto)
    _upsert_workspace_setting(workspace, "workflows.idea_refs.settle_minutes", settle_minutes)
    _upsert_workspace_setting(workspace, "workflows.discovery.enabled", discovery_enabled)
    _upsert_workspace_setting(workspace, "workflows.discovery.niche_queries", niche_queries)
    _upsert_workspace_setting(workspace, "workflows.discovery.target_group_name", target_group)
    _upsert_workspace_setting(workspace, "workflows.weekly_digest.enabled", weekly_digest_enabled)
    _upsert_workspace_setting(workspace, "workflows.weekly_digest.include_ai", weekly_digest_include_ai)

    return get_workflow_settings(workspace)


def build_workflows_settings_context(workspace: Any, user: Any, return_url: str = "") -> dict[str, Any]:
    """Build template context for the Workflows & Automations settings section."""
    if not return_url:
        return_url = reverse("automations:workspace_settings", kwargs={"workspace_id": workspace.id})

    org = workspace.organization
    has_feeds = Feed.objects.for_workspace(workspace.id).exists()
    return {
        "workflow_prefs": get_workflow_settings(workspace),
        "refs_gate": get_feature_gate(org, "idea_reference_lookup", user=user, return_url=return_url),
        "discovery_gate": get_feature_gate(
            org,
            "weekly_idea_discovery",
            user=user,
            return_url=return_url,
            has_free_fallback=has_feeds,
        ),
        "ai_gate": get_feature_gate(org, "weekly_analytics_ai", user=user, return_url=return_url),
        "has_feeds": has_feeds,
    }
