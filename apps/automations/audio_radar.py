"""WF05 — Weekly Trending Audio Radar service & 8-language original-sound filter."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import timedelta
from typing import Any

from django.utils import timezone

from apps.automations.adapters import (
    IntegrationAdapterError,
    IntegrationNotConfiguredError,
    search_tiktok_trending_audio_candidates,
)
from apps.automations.models import AutomationRun, TrendingAudioTrack
from apps.automations.settings import get_workflow_settings
from apps.credentials.gates import get_feature_gate
from apps.credentials.integrations_registry import resolve_integration_credentials
from apps.settings_manager.models import WorkspaceSetting
from apps.workspaces.models import Workspace

logger = logging.getLogger(__name__)

ORIGINAL_SOUND_PREFIXES = (
    "original sound",
    "original audio",
    "son original",
    "som original",
    "originalton",
    "sonido original",
    "suono originale",
    "origineel geluid",
)


def is_generic_original_sound(
    title: str,
    music_info: dict[str, Any] | None = None,
    video_author: str = "",
) -> bool:
    """Return True when a track is generic creator original audio in any supported language."""
    low = (title or "").casefold().strip()
    if not low or low.startswith(ORIGINAL_SOUND_PREFIXES):
        return True
    info = music_info or {}
    if info.get("is_original_sound") or info.get("is_original") or info.get("musicOriginal"):
        music_author = str(info.get("author") or info.get("musicAuthor") or "").casefold().strip()
        creator = (video_author or "").casefold().strip()
        if creator and music_author == creator:
            return True
    return False


def track_fingerprint(artist: str, title: str) -> str:
    """Compute a stable workspace-dedupe fingerprint for an (artist, title) pair."""
    norm_artist = " ".join((artist or "").casefold().split())
    norm_title = " ".join((title or "").casefold().split())
    return hashlib.sha256(json.dumps([norm_artist, norm_title]).encode("utf-8")).hexdigest()[:40]


def _build_region_query_pairs(regions: list[str], queries: list[str]) -> list[tuple[str, str]]:
    clean_regions = [r.strip().upper() for r in regions if r.strip()] or ["US", "GB", "FR"]
    clean_queries = [q.strip() for q in queries if q.strip()] or ["creator trends"]
    pairs: list[tuple[str, str]] = []
    for idx, region in enumerate(clean_regions[:3]):
        pairs.append((region, clean_queries[idx % len(clean_queries)]))
    if len(clean_queries) > 1 and clean_regions:
        extra = (clean_regions[0], clean_queries[1])
        if extra not in pairs:
            pairs.append(extra)
    return pairs


def discover_trending_audio_for_workspace(
    workspace: Workspace,
    *,
    regions: list[str] | None = None,
    niche_queries: list[str] | None = None,
    limit_per_source: int = 10,
    triggered_by: str = AutomationRun.TriggeredBy.MANUAL,
    now: Any = None,
) -> tuple[AutomationRun, list[TrendingAudioTrack]]:
    """Scan short-form trending audio across regions/queries and upsert TrendingAudioTrack rows."""
    now = now or timezone.now()
    run = AutomationRun.objects.create(
        workspace=workspace,
        workflow_key="trending_audio_radar",
        target_id=str(workspace.id),
        status=AutomationRun.Status.RUNNING,
        triggered_by=triggered_by,
        started_at=now,
    )

    creds = resolve_integration_credentials(workspace.organization, "tiktok_research")
    if not creds:
        run.status = AutomationRun.Status.FAILED
        run.error_message = "TikTok Short-Form Research integration is not configured."
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "error_message", "finished_at"])
        raise IntegrationNotConfiguredError(run.error_message)

    prefs = get_workflow_settings(workspace)
    target_regions = list(regions or prefs["trending_audio_regions"] or ["US", "GB", "FR"])
    target_queries = list(
        niche_queries
        or prefs["trending_audio_niche_queries"]
        or prefs["discovery_niche_queries"]
        or [workspace.name or "creator trends"]
    )
    pairs = _build_region_query_pairs(target_regions, target_queries)

    adapter = str(creds.get("provider") or "tikhub").strip().lower()
    api_key = str(creds.get("api_key") or "").strip()

    tallies: dict[str, dict[str, Any]] = {}
    sources_ok: dict[str, int] = {}
    errors: list[str] = []

    for region, query in pairs:
        source_key = f"tiktok_{region}_{query.replace(' ', '_')}"
        try:
            items = search_tiktok_trending_audio_candidates(
                adapter,
                api_key,
                query,
                region=region,
                count=limit_per_source,
            )
            added = 0
            for item in items:
                title = str(item.get("title") or "").strip()[:255]
                artist = str(item.get("artist") or "").strip()[:255]
                video_author = str(item.get("video_author") or "").strip()
                music_info = item.get("music_info") or {}
                if not artist or is_generic_original_sound(title, music_info, video_author):
                    continue
                fp = track_fingerprint(artist, title)
                entry = tallies.setdefault(
                    fp,
                    {
                        "fingerprint": fp,
                        "title": title,
                        "artist": artist,
                        "platforms_trending": {"tiktok"},
                        "regions": set(),
                        "niche_queries": set(),
                        "hit_count": 0,
                        "total_likes": 0,
                    },
                )
                entry["regions"].add(region)
                entry["niche_queries"].add(query)
                entry["hit_count"] += 1
                entry["total_likes"] += int(item.get("likes") or 0)
                added += 1
            sources_ok[source_key] = added
        except IntegrationAdapterError as exc:
            errors.append(f"{source_key}: {exc}")

    if not sources_ok and errors:
        run.status = AutomationRun.Status.FAILED
        run.error_message = "; ".join(errors)[:500]
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "error_message", "finished_at"])
        raise IntegrationAdapterError(run.error_message)

    ranked = sorted(
        tallies.values(),
        key=lambda t: (-t["hit_count"], -t["total_likes"], t["artist"].casefold(), t["title"].casefold()),
    )[:15]

    saved_tracks: list[TrendingAudioTrack] = []
    for row in ranked:
        region_list = sorted(row["regions"])
        query_list = sorted(row["niche_queries"])
        platform_list = sorted(row["platforms_trending"])
        usage_context = (
            f"TikTok {'/'.join(region_list)} · {', '.join(query_list)} "
            f"({row['hit_count']} top video{'s' if row['hit_count'] != 1 else ''})"
        )[:255]

        existing = TrendingAudioTrack.objects.filter(
            workspace=workspace,
            fingerprint=row["fingerprint"],
        ).first()
        if existing is not None:
            existing.title = row["title"]
            existing.artist = row["artist"]
            existing.platforms_trending = sorted(set(existing.platforms_trending or []) | set(platform_list))
            existing.regions = sorted(set(existing.regions or []) | set(region_list))
            existing.niche_queries = sorted(set(existing.niche_queries or []) | set(query_list))
            existing.hit_count = max(existing.hit_count, row["hit_count"])
            existing.total_likes = max(existing.total_likes, row["total_likes"])
            existing.usage_context = usage_context
            existing.save(
                update_fields=[
                    "title",
                    "artist",
                    "platforms_trending",
                    "regions",
                    "niche_queries",
                    "hit_count",
                    "total_likes",
                    "usage_context",
                    "last_seen_at",
                ]
            )
            saved_tracks.append(existing)
        else:
            created = TrendingAudioTrack.objects.create(
                workspace=workspace,
                fingerprint=row["fingerprint"],
                title=row["title"],
                artist=row["artist"],
                platforms_trending=platform_list,
                regions=region_list,
                niche_queries=query_list,
                hit_count=row["hit_count"],
                total_likes=row["total_likes"],
                usage_context=usage_context,
                status=TrendingAudioTrack.Status.TRENDING,
            )
            saved_tracks.append(created)

    run.status = AutomationRun.Status.SUCCEEDED
    run.summary_json = {
        "tracks_saved": len(saved_tracks),
        "sources": sources_ok,
        "errors": errors,
    }
    run.finished_at = timezone.now()
    run.save(update_fields=["status", "summary_json", "finished_at"])
    return run, saved_tracks


def run_due_weekly_trending_audio(*, now: Any = None) -> dict[str, int]:
    """Scan trending audio for enabled workspaces without a successful scan in the last 6 days."""
    now = now or timezone.now()
    enabled_ws_ids = list(
        WorkspaceSetting.objects.filter(
            key="workflows.trending_audio.enabled",
            value=True,
        ).values_list("workspace_id", flat=True)
    )
    if not enabled_ws_ids:
        return {"workspaces_checked": 0, "tracks_saved": 0}

    workspaces = Workspace.objects.select_related("organization").filter(
        id__in=enabled_ws_ids,
        is_archived=False,
    )
    cutoff = now - timedelta(days=6)
    workspaces_checked = 0
    tracks_saved = 0

    for ws in workspaces:
        prefs = get_workflow_settings(ws)
        if not prefs["trending_audio_enabled"]:
            continue
        gate = get_feature_gate(ws.organization, "trending_audio_radar")
        if not gate["allowed"]:
            continue
        recently_ran = AutomationRun.objects.filter(
            workspace=ws,
            workflow_key="trending_audio_radar",
            status=AutomationRun.Status.SUCCEEDED,
            created_at__gte=cutoff,
        ).exists()
        if recently_ran:
            continue
        workspaces_checked += 1
        try:
            _, saved = discover_trending_audio_for_workspace(
                ws,
                triggered_by=AutomationRun.TriggeredBy.SCHEDULED,
                now=now,
            )
            tracks_saved += len(saved)
        except IntegrationAdapterError as exc:
            logger.warning("Scheduled trending audio scan failed for workspace=%s: %s", ws.id, exc)

    return {"workspaces_checked": workspaces_checked, "tracks_saved": tracks_saved}
