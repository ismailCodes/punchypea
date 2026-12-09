"""Core workflow execution services for WF02A, WF03, and WF06."""

from __future__ import annotations

import logging
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from itertools import zip_longest
from typing import Any

from django.db import models, transaction
from django.utils import timezone

from apps.analytics.metrics import PLATFORM_PRIMARY
from apps.analytics.models import AccountInsightsSnapshot, PostInsightsSnapshot, WeeklyDigest
from apps.automations.adapters import (
    IntegrationAdapterError,
    IntegrationNotConfiguredError,
    generate_byok_llm_commentary,
    search_tiktok_research,
    search_youtube_videos,
)
from apps.automations.models import AutomationRun
from apps.automations.settings import get_workflow_settings
from apps.composer.models import Feed, Idea, IdeaGroup, IdeaReference, PlatformPost
from apps.credentials.gates import get_feature_gate
from apps.credentials.integrations_registry import resolve_integration_credentials
from apps.inbox.models import InboxMessage
from apps.members.models import WorkspaceMembership
from apps.notifications.engine import notify
from apps.notifications.models import EventType
from apps.settings_manager.models import WorkspaceSetting
from apps.workspaces.models import Workspace

logger = logging.getLogger(__name__)


def lookup_competitor_references_for_idea(idea: Idea, *, max_results: int = 8) -> list[IdeaReference]:
    """Fetch and persist IdeaReference rows for ``idea`` using configured org integrations."""
    org = idea.workspace.organization
    yt_creds = resolve_integration_credentials(org, "youtube_data")
    tt_creds = resolve_integration_credentials(org, "tiktok_research")

    if not yt_creds and not tt_creds:
        raise IntegrationNotConfiguredError("No competitor research provider (YouTube Data API or TikTok) configured.")

    query_parts = [idea.title.strip()]
    for tag in (idea.tags or [])[:2]:
        if isinstance(tag, str) and tag.strip() and tag.strip().lower() not in idea.title.lower():
            query_parts.append(tag.strip())
    query = " ".join(part for part in query_parts if part)[:120]

    items: list[dict[str, Any]] = []
    if yt_creds:
        items = search_youtube_videos(yt_creds["api_key"], query, max_results=max_results)
    elif tt_creds:
        items = search_tiktok_research(
            tt_creds.get("provider", "tikhub"),
            tt_creds["api_key"],
            query,
            max_results=max_results,
        )

    saved: list[IdeaReference] = []
    for item in items:
        ref, _ = IdeaReference.objects.update_or_create(
            idea=idea,
            url=item["url"],
            defaults={
                "title": item["title"],
                "platform": item["platform"],
                "channel_name": item.get("channel_name", ""),
                "view_count": item.get("view_count"),
                "thumbnail_url": item.get("thumbnail_url", ""),
                "published_at": item.get("published_at"),
            },
        )
        saved.append(ref)
    return saved


def enqueue_idea_reference_lookup(
    idea: Idea,
    *,
    triggered_by: str = AutomationRun.TriggeredBy.MANUAL,
) -> AutomationRun:
    """Create a queued AutomationRun for ``idea`` and schedule it on StudioWorker general lane."""
    from apps.automations.tasks import run_idea_reference_lookup_task

    existing = (
        AutomationRun.objects.filter(
            workspace=idea.workspace,
            workflow_key="idea_reference_lookup",
            target_id=str(idea.id),
            status__in=[AutomationRun.Status.QUEUED, AutomationRun.Status.RUNNING],
        )
        .order_by("-created_at")
        .first()
    )
    if existing is not None:
        return existing

    run = AutomationRun.objects.create(
        workspace=idea.workspace,
        workflow_key="idea_reference_lookup",
        target_id=str(idea.id),
        status=AutomationRun.Status.QUEUED,
        triggered_by=triggered_by,
    )
    run_id = str(run.id)
    transaction.on_commit(lambda: run_idea_reference_lookup_task(run_id))
    return run


def execute_idea_reference_run(run_id: str) -> AutomationRun:
    """Execute a queued ``idea_reference_lookup`` AutomationRun synchronously."""
    run = AutomationRun.objects.select_related("workspace__organization").get(id=run_id)
    run.status = AutomationRun.Status.RUNNING
    run.started_at = timezone.now()
    run.error_message = ""
    run.save(update_fields=["status", "started_at", "error_message"])

    try:
        idea = Idea.objects.select_related("workspace__organization").get(
            id=run.target_id,
            workspace=run.workspace,
        )
        saved = lookup_competitor_references_for_idea(idea)
        run.status = AutomationRun.Status.SUCCEEDED
        run.summary_json = {
            "idea_id": str(idea.id),
            "references_saved": len(saved),
        }
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "summary_json", "finished_at"])
    except (Idea.DoesNotExist, IntegrationAdapterError, Exception) as exc:
        logger.warning("Idea reference lookup failed for run=%s: %s", run_id, exc)
        run.status = AutomationRun.Status.FAILED
        run.error_message = str(exc)[:500]
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "error_message", "finished_at"])
    return run


def poll_settled_ideas_for_all_workspaces(*, now: Any = None) -> dict[str, int]:
    """Find settled Ideas in enabled workspaces and pull competitor references."""
    now = now or timezone.now()
    enabled_ws_ids = list(
        WorkspaceSetting.objects.filter(
            key="workflows.idea_refs.auto_enabled",
            value=True,
        ).values_list("workspace_id", flat=True)
    )
    if not enabled_ws_ids:
        return {"workspaces_checked": 0, "ideas_processed": 0, "runs_succeeded": 0, "runs_failed": 0}

    workspaces = Workspace.objects.select_related("organization").filter(
        id__in=enabled_ws_ids,
        is_archived=False,
    )
    ideas_processed = 0
    runs_succeeded = 0
    runs_failed = 0

    for ws in workspaces:
        prefs = get_workflow_settings(ws)
        if not prefs["idea_refs_auto_enabled"]:
            continue
        gate = get_feature_gate(ws.organization, "idea_reference_lookup")
        if not gate["allowed"]:
            continue

        cutoff = now - timedelta(minutes=prefs["idea_refs_settle_minutes"])
        in_flight_ids = set(
            AutomationRun.objects.filter(
                workspace=ws,
                workflow_key="idea_reference_lookup",
                status__in=[AutomationRun.Status.QUEUED, AutomationRun.Status.RUNNING],
            ).values_list("target_id", flat=True)
        )
        eligible = (
            Idea.objects.filter(
                workspace=ws,
                group__name__iexact="Idea",
                updated_at__lte=cutoff,
                references__isnull=True,
            )
            .exclude(id__in=[tid for tid in in_flight_ids if tid])
            .order_by("updated_at")[:10]
        )

        for idea in eligible:
            ideas_processed += 1
            run = AutomationRun.objects.create(
                workspace=ws,
                workflow_key="idea_reference_lookup",
                target_id=str(idea.id),
                status=AutomationRun.Status.QUEUED,
                triggered_by=AutomationRun.TriggeredBy.SCHEDULED,
            )
            finished = execute_idea_reference_run(str(run.id))
            if finished.status == AutomationRun.Status.SUCCEEDED:
                runs_succeeded += 1
            else:
                runs_failed += 1

    return {
        "workspaces_checked": len(workspaces),
        "ideas_processed": ideas_processed,
        "runs_succeeded": runs_succeeded,
        "runs_failed": runs_failed,
    }


_SOURCE_URL_RE = re.compile(r"^Source:\s*(https?://\S+)\s*$", re.MULTILINE)
MAX_DISCOVERY_CARDS = 5


def _normalize_title(value: str) -> str:
    return " ".join((value or "").split()).casefold()


def _extract_source_urls(description: str) -> set[str]:
    return {m.strip() for m in _SOURCE_URL_RE.findall(description or "") if m.strip()}


def run_weekly_idea_discovery_for_workspace(
    workspace: Workspace,
    *,
    triggered_by: str = AutomationRun.TriggeredBy.MANUAL,
    user: Any = None,
    now: Any = None,
) -> tuple[AutomationRun, list[Idea]]:
    """Collect candidate ideas from YouTube / RSS feeds, deduplicate, and create up to 5 Idea cards."""
    from apps.composer.views import _fetch_feed_events_for_workspace

    now = now or timezone.now()
    run = AutomationRun.objects.create(
        workspace=workspace,
        workflow_key="weekly_idea_discovery",
        target_id=str(workspace.id),
        status=AutomationRun.Status.RUNNING,
        triggered_by=triggered_by,
        started_at=now,
    )

    prefs = get_workflow_settings(workspace)
    yt_creds = resolve_integration_credentials(workspace.organization, "youtube_data")
    feeds = list(Feed.objects.for_workspace(workspace.id))

    if not yt_creds and not feeds:
        run.status = AutomationRun.Status.FAILED
        run.error_message = "No YouTube Data API key or RSS feeds configured for idea discovery."
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "error_message", "finished_at"])
        return run, []

    yt_candidates: list[dict[str, str]] = []
    rss_candidates: list[dict[str, str]] = []
    sources_used: list[str] = []
    errors: list[str] = []

    if yt_creds:
        queries = prefs["discovery_niche_queries"] or [workspace.name]
        published_after = (now - timedelta(days=7)).isoformat(timespec="seconds").replace("+00:00", "Z")
        for query in queries[:3]:
            try:
                videos = search_youtube_videos(
                    yt_creds["api_key"],
                    query,
                    max_results=5,
                    order="viewCount",
                    published_after=published_after,
                )
                sources_used.append(f"youtube:{query}")
                for v in videos:
                    views = v.get("view_count")
                    why_now = (
                        f'Top-viewed recent YouTube video for "{query}" ({views:,} views).'
                        if views is not None
                        else f'Top-viewed recent YouTube video for "{query}".'
                    )
                    yt_candidates.append(
                        {
                            "title": v["title"],
                            "url": v["url"],
                            "why_now": why_now,
                        }
                    )
            except IntegrationAdapterError as exc:
                errors.append(str(exc))

    if feeds:
        try:
            events = _fetch_feed_events_for_workspace(feeds)
            sources_used.append("rss_feeds")
            for ev in events:
                title = str(ev.get("title") or "").strip()
                link = str(ev.get("link") or "").strip()
                feed_name = str(ev.get("feed_name") or "RSS feed").strip()
                if title and link:
                    rss_candidates.append(
                        {
                            "title": title[:255],
                            "url": link[:500],
                            "why_now": f"Published recently in subscribed feed {feed_name}.",
                        }
                    )
        except Exception as exc:
            errors.append(f"RSS feed fetch failed: {exc}")

    interleaved = [item for pair in zip_longest(yt_candidates, rss_candidates) for item in pair if item is not None]

    if not interleaved and errors:
        run.status = AutomationRun.Status.FAILED
        run.error_message = "; ".join(errors)[:500]
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "error_message", "finished_at"])
        return run, []

    existing_rows = Idea.objects.filter(workspace=workspace).values_list("title", "description")
    seen_titles: set[str] = set()
    seen_urls: set[str] = set()
    for title, desc in existing_rows:
        norm = _normalize_title(title)
        if norm:
            seen_titles.add(norm)
        seen_urls.update(_extract_source_urls(desc))

    group_name = prefs["discovery_target_group_name"] or "Suggested"
    target_group = IdeaGroup.objects.filter(workspace=workspace, name__iexact=group_name).first()
    if target_group is None:
        max_pos = IdeaGroup.objects.filter(workspace=workspace).aggregate(models.Max("position"))["position__max"]
        next_pos = 0 if max_pos is None else max_pos + 1
        target_group = IdeaGroup.objects.create(workspace=workspace, name=group_name, position=next_pos)

    created_ideas: list[Idea] = []
    for cand in interleaved:
        clean_title = " ".join(cand["title"].split())[:255]
        clean_url = cand["url"].strip()
        norm_title = _normalize_title(clean_title)
        if not norm_title or not clean_url:
            continue
        if norm_title in seen_titles or clean_url in seen_urls:
            continue

        description = f"## Why now\n{cand['why_now']}\n\nSource: {clean_url}"
        idea = Idea.objects.create(
            workspace=workspace,
            author=user,
            title=clean_title,
            description=description,
            tags=["discovered"],
            group=target_group,
            status=Idea.Status.UNASSIGNED,
        )
        created_ideas.append(idea)
        seen_titles.add(norm_title)
        seen_urls.add(clean_url)
        if len(created_ideas) >= MAX_DISCOVERY_CARDS:
            break

    run.status = AutomationRun.Status.SUCCEEDED
    run.summary_json = {
        "created": len(created_ideas),
        "candidates_seen": len(interleaved),
        "sources_used": sources_used,
        "target_group": target_group.name,
        "errors": errors,
    }
    run.finished_at = timezone.now()
    run.save(update_fields=["status", "summary_json", "finished_at"])
    return run, created_ideas


def run_due_weekly_discoveries(*, now: Any = None) -> dict[str, int]:
    """Run weekly idea discovery for enabled workspaces without a run in the last 6 days."""
    now = now or timezone.now()
    enabled_ws_ids = list(
        WorkspaceSetting.objects.filter(
            key="workflows.discovery.enabled",
            value=True,
        ).values_list("workspace_id", flat=True)
    )
    if not enabled_ws_ids:
        return {"workspaces_checked": 0, "ideas_created": 0}

    workspaces = Workspace.objects.select_related("organization").filter(
        id__in=enabled_ws_ids,
        is_archived=False,
    )
    cutoff = now - timedelta(days=6)
    ideas_created = 0
    workspaces_checked = 0

    for ws in workspaces:
        prefs = get_workflow_settings(ws)
        if not prefs["discovery_enabled"]:
            continue
        recently_ran = AutomationRun.objects.filter(
            workspace=ws,
            workflow_key="weekly_idea_discovery",
            status=AutomationRun.Status.SUCCEEDED,
            created_at__gte=cutoff,
        ).exists()
        if recently_ran:
            continue
        workspaces_checked += 1
        _, created = run_weekly_idea_discovery_for_workspace(
            ws,
            triggered_by=AutomationRun.TriggeredBy.SCHEDULED,
            now=now,
        )
        ideas_created += len(created)

    return {"workspaces_checked": workspaces_checked, "ideas_created": ideas_created}


_DIGEST_METRICS = ("views", "reach", "impressions", "likes", "comments", "shares", "saves", "clicks")
_POSITIVE_WORDS = frozenset(
    {"love", "loved", "helpful", "great", "awesome", "amazing", "thanks", "thank", "good", "best"}
)
_NEGATIVE_WORDS = frozenset(
    {"confusing", "confused", "dislike", "hated", "awful", "unclear", "broken", "bad", "worst", "slow"}
)
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "that",
        "this",
        "with",
        "you",
        "your",
        "are",
        "was",
        "have",
        "from",
        "what",
        "when",
        "where",
        "how",
        "why",
        "can",
        "will",
        "just",
        "like",
        "about",
        "into",
        "more",
        "some",
        "they",
        "their",
        "them",
        "its",
        "not",
        "but",
        "all",
        "out",
        "use",
        "get",
        "one",
        "too",
    }
)


def _summarize_comments(comments: list[str]) -> dict[str, Any]:
    questions: Counter[str] = Counter()
    keywords: Counter[str] = Counter()
    sentiment_counts: Counter[str] = Counter()

    for raw in comments:
        cleaned = " ".join((raw or "").split())
        if not cleaned:
            continue
        if "?" in cleaned:
            questions[cleaned[:160]] += 1
        words = re.findall(r"[a-zA-Z0-9']+", cleaned.casefold())
        word_set = set(words)
        score = len(word_set & _POSITIVE_WORDS) - len(word_set & _NEGATIVE_WORDS)
        if score > 0:
            sentiment_counts["positive"] += 1
        elif score < 0:
            sentiment_counts["negative"] += 1
        else:
            sentiment_counts["neutral"] += 1
        for word in words:
            if len(word) >= 4 and word not in _STOPWORDS:
                keywords[word] += 1

    if sentiment_counts["positive"] and sentiment_counts["negative"]:
        tone = "mixed"
    elif sentiment_counts["positive"]:
        tone = "positive"
    elif sentiment_counts["negative"]:
        tone = "negative"
    else:
        tone = "neutral"

    return {
        "comment_count": sum(sentiment_counts.values()),
        "sentiment": tone,
        "sentiment_counts": dict(sentiment_counts),
        "viewer_questions": [{"question": q, "count": n} for q, n in questions.most_common(5)],
        "top_keywords": [{"keyword": kw, "count": n} for kw, n in keywords.most_common(8)],
    }


def _aggregate_account_totals(
    workspace: Workspace,
    start_date: date,
    end_date: date,
) -> dict[str, float]:
    rows = (
        AccountInsightsSnapshot.objects.filter(
            social_account__workspace=workspace,
            date__gte=start_date,
            date__lte=end_date,
            metric_key__in=_DIGEST_METRICS,
        )
        .values("metric_key")
        .annotate(total=models.Sum("value"))
    )
    return {row["metric_key"]: float(row["total"] or 0.0) for row in rows}


def _latest_post_metrics_in_window(
    workspace: Workspace,
    start_date: date,
    end_date: date,
) -> dict[str, dict[str, Any]]:
    snapshots = (
        PostInsightsSnapshot.objects.filter(
            platform_post__social_account__workspace=workspace,
            date__gte=start_date,
            date__lte=end_date,
        )
        .select_related(
            "platform_post",
            "platform_post__post",
            "platform_post__post__category",
            "platform_post__social_account",
        )
        .order_by("platform_post_id", "metric_key", "-date")
    )
    by_post: dict[str, dict[str, Any]] = {}
    seen_metric: set[tuple[str, str]] = set()
    for snap in snapshots:
        pp = snap.platform_post
        pid = str(pp.id)
        key = (pid, snap.metric_key)
        if key in seen_metric:
            continue
        seen_metric.add(key)
        entry = by_post.setdefault(
            pid,
            {
                "platform_post_id": pid,
                "post_id": str(pp.post_id),
                "title": (pp.effective_title or pp.effective_caption or "(Untitled post)")[:100],
                "platform": pp.social_account.platform,
                "category": pp.post.category.name if pp.post.category else "Uncategorized",
                "metrics": {},
            },
        )
        entry["metrics"][snap.metric_key] = float(snap.value or 0.0)
    return by_post


def build_weekly_digest_summary(
    workspace: Workspace,
    *,
    period_end: date | None = None,
) -> tuple[date, date, dict[str, Any]]:
    """Compute a deterministic 7-day vs prior 7-day analytics summary for ``workspace``."""
    end_date = period_end or timezone.localdate()
    start_date = end_date - timedelta(days=6)
    prior_end = start_date - timedelta(days=1)
    prior_start = prior_end - timedelta(days=6)

    cur_account = _aggregate_account_totals(workspace, start_date, end_date)
    prev_account = _aggregate_account_totals(workspace, prior_start, prior_end)

    cur_posts_map = _latest_post_metrics_in_window(workspace, start_date, end_date)
    prev_posts_map = _latest_post_metrics_in_window(workspace, prior_start, prior_end)

    cur_post_totals: dict[str, float] = defaultdict(float)
    for entry in cur_posts_map.values():
        for m_key, val in entry["metrics"].items():
            if m_key in _DIGEST_METRICS:
                cur_post_totals[m_key] += val

    prev_post_totals: dict[str, float] = defaultdict(float)
    for entry in prev_posts_map.values():
        for m_key, val in entry["metrics"].items():
            if m_key in _DIGEST_METRICS:
                prev_post_totals[m_key] += val

    totals: dict[str, dict[str, Any]] = {}
    for metric in _DIGEST_METRICS:
        cur_val = cur_account.get(metric)
        if cur_val is None:
            cur_val = cur_post_totals.get(metric, 0.0)
            prev_val = prev_post_totals.get(metric, 0.0)
            source = "posts" if (cur_val or prev_val) else "none"
        else:
            prev_val = prev_account.get(metric, 0.0)
            source = "account"
        if source == "none":
            continue
        delta_abs = round(cur_val - prev_val, 2)
        delta_pct = round(((cur_val - prev_val) / prev_val) * 100.0, 1) if prev_val > 0 else None
        totals[metric] = {
            "current": round(cur_val, 2),
            "previous": round(prev_val, 2),
            "delta_abs": delta_abs,
            "delta_pct": delta_pct,
            "source": source,
        }

    ranked_posts: list[dict[str, Any]] = []
    for entry in cur_posts_map.values():
        metrics = entry["metrics"]
        preferred = PLATFORM_PRIMARY.get(entry["platform"], "views")
        primary_metric = next(
            (m for m in (preferred, "views", "reach", "impressions", "likes") if m in metrics),
            next(iter(metrics), preferred),
        )
        primary_value = float(metrics.get(primary_metric, 0.0))
        ranked_posts.append(
            {
                "platform_post_id": entry["platform_post_id"],
                "post_id": entry["post_id"],
                "title": entry["title"],
                "platform": entry["platform"],
                "category": entry["category"],
                "primary_metric": primary_metric,
                "primary_value": round(primary_value, 2),
                "likes": round(float(metrics.get("likes", metrics.get("reactions", 0.0))), 2),
                "comments": round(float(metrics.get("comments", metrics.get("replies", 0.0))), 2),
            }
        )
    ranked_posts.sort(key=lambda r: -r["primary_value"])
    top_posts = ranked_posts[:3]
    if len(ranked_posts) > 3:
        bottom_posts = list(reversed(ranked_posts[-3:]))
    elif len(ranked_posts) >= 2:
        bottom_posts = [ranked_posts[-1]]
    else:
        bottom_posts = []

    platform_buckets: dict[str, list[float]] = defaultdict(list)
    category_buckets: dict[str, list[float]] = defaultdict(list)
    for row in ranked_posts:
        platform_buckets[row["platform"]].append(row["primary_value"])
        category_buckets[row["category"]].append(row["primary_value"])

    platform_cohorts = [
        {
            "platform": plat,
            "post_count": len(vals),
            "total_primary": round(sum(vals), 2),
            "avg_primary": round(sum(vals) / len(vals), 2),
        }
        for plat, vals in sorted(platform_buckets.items(), key=lambda kv: -sum(kv[1]))
    ]
    category_cohorts = [
        {
            "category": cat,
            "post_count": len(vals),
            "total_primary": round(sum(vals), 2),
            "avg_primary": round(sum(vals) / len(vals), 2),
        }
        for cat, vals in sorted(category_buckets.items(), key=lambda kv: -sum(kv[1]))
    ]

    comments = list(
        InboxMessage.objects.filter(
            workspace=workspace,
            message_type=InboxMessage.MessageType.COMMENT,
            received_at__date__gte=start_date,
            received_at__date__lte=end_date,
        )
        .order_by("-received_at")
        .values_list("body", flat=True)[:200]
    )
    comment_insights = _summarize_comments(comments)

    published_count = PlatformPost.objects.filter(
        social_account__workspace=workspace,
        status=PlatformPost.Status.PUBLISHED,
        published_at__date__gte=start_date,
        published_at__date__lte=end_date,
    ).count()

    summary = {
        "period_start": start_date.isoformat(),
        "period_end": end_date.isoformat(),
        "prior_start": prior_start.isoformat(),
        "prior_end": prior_end.isoformat(),
        "published_posts": published_count,
        "posts_with_snapshots": len(ranked_posts),
        "totals": totals,
        "top_posts": top_posts,
        "bottom_posts": bottom_posts,
        "platform_cohorts": platform_cohorts,
        "category_cohorts": category_cohorts,
        "comment_insights": comment_insights,
    }
    return start_date, end_date, summary


def _build_digest_llm_prompt(workspace: Workspace, summary: dict[str, Any]) -> str:
    lines = [
        f"Workspace: {workspace.name}",
        f"Window: {summary['period_start']} to {summary['period_end']} vs prior 7 days",
        f"Published posts: {summary['published_posts']}, Ranked posts: {summary['posts_with_snapshots']}",
    ]
    for metric, data in summary.get("totals", {}).items():
        delta = f"{data['delta_pct']:+.1f}%" if data.get("delta_pct") is not None else "n/a"
        lines.append(f"- {metric}: {data['current']} (prev {data['previous']}, delta {delta})")
    if summary.get("top_posts"):
        lines.append("Top posts:")
        for p in summary["top_posts"]:
            lines.append(f"  * {p['title']} ({p['platform']}): {p['primary_value']} {p['primary_metric']}")
    if summary.get("bottom_posts"):
        lines.append("Lowest posts:")
        for p in summary["bottom_posts"]:
            lines.append(f"  * {p['title']} ({p['platform']}): {p['primary_value']} {p['primary_metric']}")
    ci = summary.get("comment_insights") or {}
    if ci.get("comment_count"):
        lines.append(f"Comments analyzed: {ci['comment_count']} (tone: {ci['sentiment']})")
        for q in ci.get("viewer_questions", [])[:3]:
            lines.append(f"  ? {q['question']}")
    return "\n".join(lines)


def generate_weekly_digest_for_workspace(
    workspace: Workspace,
    *,
    period_end: date | None = None,
    triggered_by: str = AutomationRun.TriggeredBy.MANUAL,
    include_ai: bool | None = None,
    notify_users: bool = True,
) -> tuple[WeeklyDigest, AutomationRun]:
    """Build deterministic weekly digest, optionally enrich with BYOK LLM, and notify members."""
    now = timezone.now()
    run = AutomationRun.objects.create(
        workspace=workspace,
        workflow_key="weekly_analytics_digest",
        target_id=str(workspace.id),
        status=AutomationRun.Status.RUNNING,
        triggered_by=triggered_by,
        started_at=now,
    )

    prefs = get_workflow_settings(workspace)
    use_ai = prefs["weekly_digest_include_ai"] if include_ai is None else bool(include_ai)
    start_date, end_date, summary = build_weekly_digest_summary(workspace, period_end=period_end)

    ai_narrative = ""
    if use_ai:
        llm_creds = resolve_integration_credentials(workspace.organization, "llm")
        if llm_creds:
            try:
                ai_narrative = generate_byok_llm_commentary(
                    llm_creds,
                    _build_digest_llm_prompt(workspace, summary),
                )
            except IntegrationAdapterError as exc:
                logger.warning("BYOK LLM commentary skipped for workspace=%s: %s", workspace.id, exc)
                summary["ai_error"] = str(exc)[:220]

    digest = WeeklyDigest.objects.create(
        workspace=workspace,
        period_start=start_date,
        period_end=end_date,
        summary_json=summary,
        ai_narrative=ai_narrative,
    )

    notified_count = 0
    if notify_users:
        recipients = (
            WorkspaceMembership.objects.filter(
                workspace=workspace,
                workspace_role__in=[
                    WorkspaceMembership.WorkspaceRole.OWNER,
                    WorkspaceMembership.WorkspaceRole.MANAGER,
                    WorkspaceMembership.WorkspaceRole.EDITOR,
                ],
            )
            .select_related("user")
            .distinct()
        )
        title = f"Weekly Insights ready for {workspace.name}"
        body = (
            ai_narrative[:240]
            if ai_narrative
            else f"Period {start_date.isoformat()} to {end_date.isoformat()} · {summary['posts_with_snapshots']} ranked posts."
        )
        for membership in recipients:
            if notify(
                user=membership.user,
                event_type=EventType.REPORT_GENERATED,
                title=title,
                body=body,
                data={"workspace_id": str(workspace.id), "digest_id": str(digest.id)},
            ):
                notified_count += 1

    run.status = AutomationRun.Status.SUCCEEDED
    run.summary_json = {
        "digest_id": str(digest.id),
        "period_start": start_date.isoformat(),
        "period_end": end_date.isoformat(),
        "has_ai_narrative": bool(ai_narrative),
        "notified_users": notified_count,
    }
    run.finished_at = timezone.now()
    run.save(update_fields=["status", "summary_json", "finished_at"])
    return digest, run


def run_due_weekly_digests(*, now: Any = None) -> dict[str, int]:
    """Generate weekly digests for enabled workspaces without a digest in the last 6 days."""
    now = now or timezone.now()
    enabled_ws_ids = list(
        WorkspaceSetting.objects.filter(
            key="workflows.weekly_digest.enabled",
            value=True,
        ).values_list("workspace_id", flat=True)
    )
    if not enabled_ws_ids:
        return {"workspaces_checked": 0, "digests_created": 0}

    workspaces = Workspace.objects.select_related("organization").filter(
        id__in=enabled_ws_ids,
        is_archived=False,
    )
    cutoff = now - timedelta(days=6)
    digests_created = 0
    workspaces_checked = 0

    for ws in workspaces:
        prefs = get_workflow_settings(ws)
        if not prefs["weekly_digest_enabled"]:
            continue
        if WeeklyDigest.objects.filter(workspace=ws, created_at__gte=cutoff).exists():
            continue
        workspaces_checked += 1
        generate_weekly_digest_for_workspace(
            ws,
            triggered_by=AutomationRun.TriggeredBy.SCHEDULED,
            notify_users=True,
        )
        digests_created += 1

    return {"workspaces_checked": workspaces_checked, "digests_created": digests_created}
