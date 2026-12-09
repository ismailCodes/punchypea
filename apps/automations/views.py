"""Workspace-level Workflows Hub, Trending Audio Radar, Video Analysis, and Settings views."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.automations.adapters import IntegrationAdapterError
from apps.automations.audio_radar import discover_trending_audio_for_workspace
from apps.automations.models import AutomationRun, TrendingAudioTrack
from apps.automations.settings import build_workflows_settings_context, save_workflow_settings
from apps.automations.video_analysis import VideoAnalysisError
from apps.automations.video_workflows import (
    analyze_reference_pacing_to_board,
    extract_shot_angles_to_board,
)
from apps.boards.models import Board
from apps.boards.serializers import serialize_item
from apps.composer.models import Feed, Idea
from apps.credentials.gates import get_feature_gate, require_feature_gate
from apps.members.decorators import require_permission
from apps.members.models import WorkspaceMembership
from apps.social_accounts.models import AnalyticsPlatformConfig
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


def _wants_json(request: HttpRequest) -> bool:
    accept = request.headers.get("Accept", "")
    if "application/json" in accept and "text/html" not in accept:
        return True
    return request.POST.get("response_format") == "json"


def _build_hub_cards(workspace: Workspace, user: Any, return_url: str) -> list[dict[str, Any]]:
    org = workspace.organization
    has_feeds = Feed.objects.for_workspace(workspace.id).exists()
    refs_gate = get_feature_gate(org, "idea_reference_lookup", user=user, return_url=return_url)
    shot_gate = get_feature_gate(org, "shot_angle_extractor", user=user, return_url=return_url)
    discovery_gate = get_feature_gate(
        org,
        "weekly_idea_discovery",
        user=user,
        return_url=return_url,
        has_free_fallback=has_feeds,
    )
    pacing_gate = get_feature_gate(
        org,
        "style_pacing_analyzer",
        user=user,
        return_url=return_url,
        has_free_fallback=True,
    )
    audio_gate = get_feature_gate(org, "trending_audio_radar", user=user, return_url=return_url)
    ai_gate = get_feature_gate(
        org,
        "weekly_analytics_ai",
        user=user,
        return_url=return_url,
        has_free_fallback=True,
    )
    analytics_available = bool(AnalyticsPlatformConfig.enabled_platforms())

    def _status_for(gate: dict[str, Any], *, always_free: bool = False) -> str:
        if gate["allowed"]:
            return "ready"
        if always_free or gate["fallback_active"]:
            return "free_baseline"
        return "needs_key"

    return [
        {
            "code": "WF02A",
            "title": "Competitor References",
            "description": "Search top-performing public videos matching an Idea card's topic and tags.",
            "status": _status_for(refs_gate),
            "gate": refs_gate,
            "open_url": reverse("composer:create_landing", kwargs={"workspace_id": workspace.id}),
            "open_label": "Open Ideas",
            "upgrade_note": "",
        },
        {
            "code": "WF02B",
            "title": "Shot-Angle Extractor",
            "description": "Sample an opening contact sheet and extract hook, payoff, and 6–8 camera angles onto Canvas.",
            "status": _status_for(shot_gate),
            "gate": shot_gate,
            "open_url": reverse("boards:board_list", kwargs={"workspace_id": workspace.id}),
            "open_label": "Open Canvas",
            "upgrade_note": "",
        },
        {
            "code": "WF03",
            "title": "Weekly Idea Discovery",
            "description": "Create up to 5 deduplicated candidate Idea cards weekly from niche queries or workspace RSS feeds.",
            "status": _status_for(discovery_gate),
            "gate": discovery_gate,
            "open_url": reverse("composer:create_landing", kwargs={"workspace_id": workspace.id}),
            "open_label": "Open Ideas",
            "upgrade_note": "Add an RSS feed in Ideas or connect YouTube Data API for niche trend search."
            if not discovery_gate["allowed"] and discovery_gate["fallback_active"]
            else "",
        },
        {
            "code": "WF04",
            "title": "Video Pacing & Style Brief",
            "description": "Measure shot cadence, tempo (BPM), and audio loudness, with optional Vision AI framing notes.",
            "status": _status_for(pacing_gate, always_free=True),
            "gate": pacing_gate,
            "open_url": reverse("boards:board_list", kwargs={"workspace_id": workspace.id}),
            "open_label": "Open Canvas",
            "upgrade_note": "0-key deterministic pacing active · optional BYOK AI framing & vibe notes",
        },
        {
            "code": "WF05",
            "title": "Trending Audio Radar",
            "description": "Surface non-original trending short-form audio tracks across your target regions and niches.",
            "status": _status_for(audio_gate),
            "gate": audio_gate,
            "open_url": reverse("automations:trending_audio", kwargs={"workspace_id": workspace.id}),
            "open_label": "Open Audio Radar",
            "upgrade_note": "",
        },
        {
            "code": "WF06",
            "title": "Weekly Analytics Digest",
            "description": "Roll up 7-day vs. prior 7-day post metrics, viewer questions, and optional AI commentary.",
            "status": _status_for(ai_gate, always_free=True),
            "gate": ai_gate,
            "open_url": (
                reverse("analytics:index", kwargs={"workspace_id": workspace.id})
                if analytics_available
                else reverse("automations:workspace_settings", kwargs={"workspace_id": workspace.id})
            ),
            "open_label": "Open Analytics" if analytics_available else "Open Settings",
            "upgrade_note": "0-key deterministic digest active · optional BYOK AI narrative",
        },
    ]


@login_required
@require_GET
def workflows_hub(request: HttpRequest, workspace_id) -> HttpResponse:
    """Creator-facing Workflows Hub mounted at /workspace/<id>/automations/."""
    workspace, is_owner_or_manager = _get_workspace_and_role(request, workspace_id)
    cards = _build_hub_cards(workspace, request.user, request.get_full_path())
    recent_runs = AutomationRun.objects.for_workspace(workspace.id).order_by("-created_at")[:20]
    return render(
        request,
        "automations/hub.html",
        {
            "workspace": workspace,
            "workflow_cards": cards,
            "recent_runs": recent_runs,
            "is_owner_or_manager": is_owner_or_manager,
        },
    )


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


@login_required
@require_GET
def trending_audio_radar(request: HttpRequest, workspace_id) -> HttpResponse:
    """WF05 Trending Audio Radar page mounted at /workspace/<id>/audio/."""
    workspace, _ = _get_workspace_and_role(request, workspace_id)
    status_filter = (request.GET.get("status") or "all").strip().lower()
    valid_statuses = {choice[0] for choice in TrendingAudioTrack.Status.choices}
    qs = TrendingAudioTrack.objects.for_workspace(workspace.id)
    if status_filter in valid_statuses:
        qs = qs.filter(status=status_filter)
    else:
        status_filter = "all"

    audio_gate = get_feature_gate(
        workspace.organization,
        "trending_audio_radar",
        user=request.user,
        return_url=request.get_full_path(),
    )
    membership = getattr(request, "workspace_membership", None)
    can_edit = bool(membership and membership.effective_permissions.get("create_posts", False))

    status_counts = {
        "all": TrendingAudioTrack.objects.for_workspace(workspace.id).count(),
        "trending": TrendingAudioTrack.objects.for_workspace(workspace.id)
        .filter(status=TrendingAudioTrack.Status.TRENDING)
        .count(),
        "saved": TrendingAudioTrack.objects.for_workspace(workspace.id)
        .filter(status=TrendingAudioTrack.Status.SAVED)
        .count(),
        "cleared": TrendingAudioTrack.objects.for_workspace(workspace.id)
        .filter(status=TrendingAudioTrack.Status.CLEARED)
        .count(),
        "used": TrendingAudioTrack.objects.for_workspace(workspace.id)
        .filter(status=TrendingAudioTrack.Status.USED)
        .count(),
    }

    ctx = {
        "workspace": workspace,
        "tracks": list(qs[:60]),
        "status_filter": status_filter,
        "status_choices": TrendingAudioTrack.Status.choices,
        "status_counts": status_counts,
        "audio_gate": audio_gate,
        "can_edit": can_edit,
    }
    if request.headers.get("HX-Request") and request.GET.get("partial") == "1":
        return render(request, "automations/partials/_trending_audio_list.html", ctx)
    return render(request, "automations/trending_audio.html", ctx)


@login_required
@require_permission("create_posts")
@require_POST
def trending_audio_scan(request: HttpRequest, workspace_id) -> HttpResponse:
    """Trigger a WF05 Trending Audio Radar scan (gated by tiktok_research)."""
    workspace, _ = _get_workspace_and_role(request, workspace_id)

    @require_feature_gate("trending_audio_radar")
    def _gated(req: HttpRequest, **_kw) -> HttpResponse:
        raw_queries = str(req.POST.get("niche_queries") or "").strip()
        queries = [q.strip() for q in raw_queries.split(",") if q.strip()] or None
        error_msg = ""
        try:
            discover_trending_audio_for_workspace(workspace, niche_queries=queries)
        except IntegrationAdapterError as exc:
            error_msg = str(exc)

        status_filter = (req.POST.get("status") or req.GET.get("status") or "all").strip().lower()
        valid_statuses = {choice[0] for choice in TrendingAudioTrack.Status.choices}
        qs = TrendingAudioTrack.objects.for_workspace(workspace.id)
        if status_filter in valid_statuses:
            qs = qs.filter(status=status_filter)
        else:
            status_filter = "all"

        return render(
            req,
            "automations/partials/_trending_audio_list.html",
            {
                "workspace": workspace,
                "tracks": list(qs[:60]),
                "status_filter": status_filter,
                "status_choices": TrendingAudioTrack.Status.choices,
                "can_edit": True,
                "scan_error": error_msg,
            },
        )

    return _gated(request, workspace_id=workspace_id)


@login_required
@require_permission("create_posts")
@require_POST
def trending_audio_status(request: HttpRequest, workspace_id, track_id) -> HttpResponse:
    """Update a TrendingAudioTrack status (trending | saved | cleared | used) via HTMX."""
    workspace, _ = _get_workspace_and_role(request, workspace_id)
    track = get_object_or_404(TrendingAudioTrack, id=track_id, workspace=workspace)
    new_status = str(request.POST.get("status") or "").strip().lower()
    valid_statuses = {choice[0] for choice in TrendingAudioTrack.Status.choices}
    if new_status not in valid_statuses:
        return HttpResponse("Invalid track status.", status=400)

    track.status = new_status
    update_fields = ["status", "last_seen_at"]
    if "notes" in request.POST:
        track.notes = str(request.POST.get("notes") or "")[:1000]
        update_fields.append("notes")
    track.save(update_fields=update_fields)

    if request.headers.get("HX-Request"):
        return render(
            request,
            "automations/partials/_trending_audio_row.html",
            {
                "workspace": workspace,
                "track": track,
                "status_choices": TrendingAudioTrack.Status.choices,
                "can_edit": True,
            },
        )
    return redirect("automations:trending_audio", workspace_id=workspace.id)


@login_required
@require_permission("create_posts")
@require_POST
def extract_shot_angles_view(request: HttpRequest, workspace_id) -> HttpResponse:
    """WF02B endpoint: extract 6–8 camera angles onto a Board (gated by BYOK LLM)."""
    workspace, _ = _get_workspace_and_role(request, workspace_id)

    @require_feature_gate("shot_angle_extractor")
    def _gated(req: HttpRequest, **_kw) -> HttpResponse:
        board_id = str(req.POST.get("board_id") or "").strip()
        idea_id = str(req.POST.get("idea_id") or "").strip()
        board = get_object_or_404(Board, id=board_id, workspace=workspace, is_archived=False) if board_id else None
        idea = get_object_or_404(Idea, id=idea_id, workspace=workspace) if idea_id else None

        try:
            result = extract_shot_angles_to_board(
                workspace=workspace,
                user=req.user,
                board=board,
                idea=idea,
                media_asset_id=str(req.POST.get("media_asset_id") or ""),
                uploaded_file=req.FILES.get("file"),
                video_url=str(req.POST.get("video_url") or ""),
            )
        except (VideoAnalysisError, IntegrationAdapterError) as exc:
            if _wants_json(req):
                return JsonResponse({"error": str(exc)}, status=400)
            return render(
                req,
                "automations/partials/_idea_shot_angles_result.html",
                {"workspace": workspace, "error": str(exc)},
                status=400,
            )

        if _wants_json(req):
            return JsonResponse(
                {
                    "ok": True,
                    "board_id": str(result["board"].id),
                    "board_url": result["board_url"],
                    "items": [serialize_item(it) for it in result["items"]],
                    "hook_beat": result["hook_beat"],
                    "payoff_shot": result["payoff_shot"],
                    "angles_count": len(result["angles"]),
                },
                status=201,
            )

        return render(
            req,
            "automations/partials/_idea_shot_angles_result.html",
            {
                "workspace": workspace,
                "board": result["board"],
                "board_url": result["board_url"],
                "hook_beat": result["hook_beat"],
                "payoff_shot": result["payoff_shot"],
                "angles": result["angles"],
            },
        )

    return _gated(request, workspace_id=workspace_id)


@login_required
@require_permission("create_posts")
@require_POST
def analyze_pacing_view(request: HttpRequest, workspace_id) -> HttpResponse:
    """WF04 endpoint: measure deterministic pacing/tempo/loudness (+ optional Vision AI) onto a Board."""
    workspace, _ = _get_workspace_and_role(request, workspace_id)
    board_id = str(request.POST.get("board_id") or "").strip()
    board = get_object_or_404(Board, id=board_id, workspace=workspace, is_archived=False)

    try:
        result = analyze_reference_pacing_to_board(
            workspace=workspace,
            user=request.user,
            board=board,
            media_asset_id=str(request.POST.get("media_asset_id") or ""),
            uploaded_file=request.FILES.get("file"),
            video_url=str(request.POST.get("video_url") or ""),
        )
    except VideoAnalysisError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    return JsonResponse(
        {
            "ok": True,
            "item": serialize_item(result["item"]),
            "metrics": result["metrics"],
        },
        status=201,
    )
