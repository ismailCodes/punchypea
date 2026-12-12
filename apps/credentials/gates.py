"""Feature gate evaluation and view decorators for external integrations."""

from __future__ import annotations

import functools
from typing import Any
from urllib.parse import urlencode

from django.shortcuts import render
from django.urls import reverse

from apps.credentials.integrations_registry import (
    get_integration_spec,
    resolve_integration_status,
)
from apps.members.models import OrgMembership, has_org_permission

FEATURE_REQUIREMENTS: dict[str, dict[str, Any]] = {
    "idea_reference_lookup": {
        "label": "Competitor Reference Lookup",
        "required_any": ["youtube_data", "tiktok_research"],
        "preferred": "youtube_data",
        "free_fallback": None,
        "description": "Search top-performing competitor videos and stats for an idea card.",
    },
    "weekly_idea_discovery": {
        "label": "Weekly Idea Discovery",
        "required_any": ["youtube_data", "google_search_console"],
        "preferred": "youtube_data",
        "free_fallback": "rss_feeds",
        "description": "Discover new content ideas from niche trends or subscribed RSS feeds.",
    },
    "weekly_analytics_ai": {
        "label": "AI Analytics Commentary",
        "required_any": ["llm"],
        "preferred": "llm",
        "free_fallback": "deterministic_digest",
        "description": "Generate an AI commentary summary alongside deterministic weekly metrics.",
    },
    "unsplash_stock_photos": {
        "label": "Unsplash Stock Photos",
        "required_any": ["unsplash"],
        "preferred": "unsplash",
        "free_fallback": None,
        "description": "Search and import high-resolution stock photos from Unsplash.",
    },
    "shot_angle_extractor": {
        "label": "Shot-Angle Extractor",
        "required_any": ["llm"],
        "preferred": "llm",
        "free_fallback": None,
        "description": "Extract hook beat, payoff shot, and 6–8 reusable camera angles from a reference clip onto your Canvas.",
    },
    "style_pacing_analyzer": {
        "label": "Video Pacing & Style Brief",
        "required_any": ["llm"],
        "preferred": "llm",
        "free_fallback": "deterministic_pacing",
        "description": "Measure shot cadence, tempo (BPM), and audio loudness, with optional BYOK Vision AI framing and vibe notes.",
    },
    "trending_audio_radar": {
        "label": "Trending Audio Radar",
        "required_any": ["tiktok_research"],
        "preferred": "tiktok_research",
        "free_fallback": None,
        "description": "Discover trending non-original short-form audio tracks across your target regions and niches.",
    },
    "drive_footage_indexer": {
        "label": "Drive Footage Visual Indexer",
        "required_any": ["footage_indexer"],
        "preferred": "footage_indexer",
        "free_fallback": None,
        "description": "Select Google Drive folders, index footage with SigLIP 2 into Firebase Spark Free Tier, and search/import clips.",
    },
}


def _is_user_org_admin(user: Any, org: Any) -> bool:
    if not user or not getattr(user, "is_authenticated", False) or org is None:
        return False
    org_id = getattr(org, "id", org)
    membership = OrgMembership.objects.filter(user=user, organization_id=org_id).first()
    return has_org_permission(membership, "manage_integrations")


def build_integrations_url(highlight: str = "", return_url: str = "") -> str:
    base = reverse("credentials:integrations_list")
    params: dict[str, str] = {}
    if highlight:
        params["highlight"] = highlight
    if return_url:
        params["next"] = return_url
    return f"{base}?{urlencode(params)}" if params else base


def get_feature_gate(
    org: Any,
    feature_key: str,
    user: Any = None,
    return_url: str = "",
    *,
    has_free_fallback: bool | None = None,
) -> dict[str, Any]:
    """Evaluate whether ``org`` has the external integration(s) for ``feature_key``."""
    spec = FEATURE_REQUIREMENTS[feature_key]
    required_any: list[str] = list(spec.get("required_any") or [])
    configured: list[dict[str, str]] = []
    missing: list[dict[str, str]] = []

    for slug in required_any:
        provider_spec = get_integration_spec(slug)
        label = provider_spec.name if provider_spec else slug
        status = resolve_integration_status(org, slug)
        entry = {
            "slug": slug,
            "label": label,
            "source": status.get("source") or "",
            "settings_url": build_integrations_url(highlight=slug, return_url=return_url),
        }
        if status["configured"]:
            configured.append(entry)
        else:
            missing.append(entry)

    allowed = bool(configured)
    preferred = spec.get("preferred") or (required_any[0] if required_any else "")
    primary_missing = next((m for m in missing if m["slug"] == preferred), missing[0] if missing else None)

    fallback_name = spec.get("free_fallback")
    if has_free_fallback is None:
        fallback_available = bool(fallback_name)
    else:
        fallback_available = bool(fallback_name) and bool(has_free_fallback)

    fallback_active = (not allowed) and fallback_available
    is_org_admin = _is_user_org_admin(user, org)
    primary_label = primary_missing["label"] if primary_missing else ""
    settings_url = primary_missing["settings_url"] if primary_missing else build_integrations_url(return_url=return_url)

    return {
        "feature_key": feature_key,
        "feature_label": spec["label"],
        "description": spec["description"],
        "allowed": allowed,
        "fallback_active": fallback_active,
        "fallback_name": fallback_name,
        "configured_providers": configured,
        "missing_providers": missing,
        "primary_missing": primary_missing,
        "primary_missing_label": primary_label,
        "settings_url": settings_url,
        "is_org_admin": is_org_admin,
        "admin_cta": f"Configure {primary_label} in Settings →" if primary_label else "Configure in Settings →",
        "non_admin_message": (
            f"Ask an organization admin to connect {primary_label}."
            if primary_label
            else "Ask an organization admin to connect an integration."
        ),
    }


def _resolve_org_for_request(request: Any, kwargs: dict[str, Any]) -> Any:
    org = getattr(request, "org", None)
    if org is not None:
        return org
    workspace = getattr(request, "workspace", None)
    if workspace is not None:
        return workspace.organization
    workspace_id = kwargs.get("workspace_id")
    if workspace_id:
        from apps.workspaces.models import Workspace

        ws = Workspace.objects.select_related("organization").filter(id=workspace_id).first()
        if ws is not None:
            return ws.organization
    return None


def require_feature_gate(feature_key: str):
    """Decorator returning HTTP 412 with ``_integration_required.html`` when unconfigured."""

    def decorator(view_func):
        @functools.wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            org = _resolve_org_for_request(request, kwargs)
            return_url = request.META.get("HTTP_REFERER") or request.get_full_path()
            gate = get_feature_gate(org, feature_key, user=request.user, return_url=return_url)
            if not gate["allowed"]:
                return render(
                    request,
                    "credentials/_integration_required.html",
                    {"gate": gate},
                    status=412,
                )
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator
