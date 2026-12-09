"""Comprehensive tests for Stage 4 native workflows (WF02A, WF03, WF06) & StudioWorker tasks."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock, patch

from background_task.models import Task
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.analytics.models import AccountInsightsSnapshot, PostInsightsSnapshot, WeeklyDigest
from apps.automations.models import AutomationRun
from apps.automations.services import (
    build_weekly_digest_summary,
    execute_idea_reference_run,
    generate_weekly_digest_for_workspace,
    poll_settled_ideas_for_all_workspaces,
    run_due_weekly_digests,
    run_due_weekly_discoveries,
    run_weekly_idea_discovery_for_workspace,
)
from apps.automations.settings import get_workflow_settings
from apps.common.worker import PUBLISHING_TASK_NAMES
from apps.composer.models import (
    ContentCategory,
    Feed,
    Idea,
    IdeaGroup,
    IdeaReference,
    PlatformPost,
    Post,
)
from apps.credentials.models import ExternalIntegration
from apps.inbox.models import InboxMessage
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.notifications.models import EventType, Notification
from apps.organizations.models import Organization
from apps.settings_manager.models import WorkspaceSetting
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace


def _mock_http_response(status_code=200, json_data=None, content=b""):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json = MagicMock(return_value=json_data or {})
    resp.content = content
    resp.headers = {}
    return resp


class AutomationsTaskRegistrationAndSettingsTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Auto Org")
        self.ws = Workspace.objects.create(organization=self.org, name="Auto WS")
        self.owner = User.objects.create_user(email="owner@auto.test", password="pw", tos_accepted_at=timezone.now())
        self.editor = User.objects.create_user(email="editor@auto.test", password="pw", tos_accepted_at=timezone.now())
        OrgMembership.objects.create(user=self.owner, organization=self.org, org_role=OrgMembership.OrgRole.OWNER)
        OrgMembership.objects.create(user=self.editor, organization=self.org, org_role=OrgMembership.OrgRole.MEMBER)
        WorkspaceMembership.objects.create(
            user=self.owner, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )
        WorkspaceMembership.objects.create(
            user=self.editor, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.EDITOR
        )

    def test_recurring_tasks_registered_and_routed_to_general_lane(self):
        expected = {
            "poll_settled_idea_references",
            "run_weekly_idea_discovery",
            "run_weekly_analytics_digest",
            "run_weekly_trending_audio",
        }
        for verbose_name in expected:
            task = Task.objects.filter(verbose_name=verbose_name).first()
            self.assertIsNotNone(task, f"Missing Task registration for {verbose_name}")
            self.assertNotIn(task.task_name, PUBLISHING_TASK_NAMES)

    @override_settings(YOUTUBE_DATA_API_KEY="", BYOK_LLM_API_KEY="")
    def test_workspace_workflows_settings_ui_and_persistence(self):
        url = reverse("automations:workspace_settings", kwargs={"workspace_id": self.ws.id})

        # Non-owner/manager cannot POST
        self.client.force_login(self.editor)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url, {"weekly_digest_enabled": "1"}).status_code, 403)

        # Owner saves without org integrations: auto_enabled & include_ai stay False
        self.client.force_login(self.owner)
        resp = self.client.post(
            url,
            {
                "idea_refs_auto_enabled": "1",
                "idea_refs_settle_minutes": "45",
                "discovery_enabled": "1",
                "discovery_niche_queries": "meal prep, batch cooking",
                "discovery_target_group_name": "Suggested",
                "weekly_digest_enabled": "1",
                "weekly_digest_include_ai": "1",
            },
        )
        self.assertEqual(resp.status_code, 302)
        prefs = get_workflow_settings(self.ws)
        self.assertFalse(prefs["idea_refs_auto_enabled"])
        self.assertEqual(prefs["idea_refs_settle_minutes"], 45)
        self.assertFalse(prefs["discovery_enabled"])  # no feeds and no YouTube key
        self.assertEqual(prefs["discovery_niche_queries"], ["meal prep", "batch cooking"])
        self.assertTrue(prefs["weekly_digest_enabled"])
        self.assertFalse(prefs["weekly_digest_include_ai"])

        # Connect keys -> toggles persist as True
        ExternalIntegration.objects.create(
            organization=self.org, provider="youtube_data", credentials={"api_key": "yt-key"}
        )
        ExternalIntegration.objects.create(
            organization=self.org, provider="llm", credentials={"provider": "openai", "api_key": "sk-key"}
        )
        self.client.post(
            url,
            {
                "idea_refs_auto_enabled": "1",
                "idea_refs_settle_minutes": "90",
                "discovery_enabled": "1",
                "discovery_niche_queries": "lighting",
                "discovery_target_group_name": "Queue",
                "weekly_digest_enabled": "1",
                "weekly_digest_include_ai": "1",
            },
        )
        prefs = get_workflow_settings(self.ws)
        self.assertTrue(prefs["idea_refs_auto_enabled"])
        self.assertEqual(prefs["idea_refs_settle_minutes"], 90)
        self.assertTrue(prefs["discovery_enabled"])
        self.assertEqual(prefs["discovery_target_group_name"], "Queue")
        self.assertTrue(prefs["weekly_digest_include_ai"])


class CompetitorReferenceLookupTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Refs Org")
        self.ws = Workspace.objects.create(organization=self.org, name="Refs WS")
        self.owner = User.objects.create_user(email="refs@test.com", password="pw", tos_accepted_at=timezone.now())
        OrgMembership.objects.create(user=self.owner, organization=self.org, org_role=OrgMembership.OrgRole.OWNER)
        WorkspaceMembership.objects.create(
            user=self.owner, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )
        self.idea_group = IdeaGroup.objects.create(workspace=self.ws, name="Idea", position=0)
        self.other_group = IdeaGroup.objects.create(workspace=self.ws, name="In Progress", position=1)
        self.idea = Idea.objects.create(
            workspace=self.ws,
            author=self.owner,
            group=self.idea_group,
            title="Camera Lighting Breakdown",
            description="Plan a 60s lighting breakdown.",
            tags=["lighting"],
        )
        self.client.force_login(self.owner)

    @override_settings(YOUTUBE_DATA_API_KEY="", TIKTOK_RESEARCH_API_KEY="")
    def test_gated_when_unconfigured_and_412_on_post(self):
        page_url = reverse("composer:idea_page", kwargs={"workspace_id": self.ws.id, "idea_id": self.idea.id})
        page_resp = self.client.get(page_url)
        self.assertEqual(page_resp.status_code, 200)
        self.assertContains(page_resp, 'aria-disabled="true"')
        self.assertContains(page_resp, "Configure YouTube Data API v3 in Settings")
        # Contrast fix: link styling scoped to .idea-body a, not .idea-page a
        self.assertContains(page_resp, ".idea-body a")
        self.assertNotContains(page_resp, ".idea-page a {")

        find_url = reverse(
            "composer:idea_find_references", kwargs={"workspace_id": self.ws.id, "idea_id": self.idea.id}
        )
        post_resp = self.client.post(find_url, HTTP_HX_REQUEST="true")
        self.assertEqual(post_resp.status_code, 412)
        self.assertContains(post_resp, "Competitor Reference Lookup requires an integration key", status_code=412)

    @patch("apps.automations.adapters.httpx.get")
    def test_enqueue_execute_and_htmx_polling_lifecycle(self, mock_get):
        ExternalIntegration.objects.create(
            organization=self.org,
            provider="youtube_data",
            credentials={"api_key": "yt-test-key"},
        )
        find_url = reverse(
            "composer:idea_find_references", kwargs={"workspace_id": self.ws.id, "idea_id": self.idea.id}
        )
        status_url = reverse(
            "composer:idea_references_status", kwargs={"workspace_id": self.ws.id, "idea_id": self.idea.id}
        )

        with self.captureOnCommitCallbacks(execute=False):
            resp = self.client.post(find_url, HTTP_HX_REQUEST="true")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'hx-trigger="every 2s"')

        run = AutomationRun.objects.get(
            workspace=self.ws, workflow_key="idea_reference_lookup", target_id=str(self.idea.id)
        )
        self.assertEqual(run.status, AutomationRun.Status.QUEUED)

        mock_get.side_effect = [
            _mock_http_response(
                200,
                {
                    "items": [
                        {
                            "id": {"videoId": "vid12345678"},
                            "snippet": {
                                "title": "Softbox vs Key Light &amp; Fill",
                                "channelTitle": "Lighting Lab",
                                "publishedAt": "2026-11-01T12:00:00Z",
                                "thumbnails": {"high": {"url": "https://img.example/1.jpg"}},
                            },
                        }
                    ]
                },
            ),
            _mock_http_response(
                200,
                {
                    "items": [
                        {
                            "id": "vid12345678",
                            "snippet": {
                                "title": "Softbox vs Key Light &amp; Fill",
                                "channelTitle": "Lighting Lab",
                                "publishedAt": "2026-11-01T12:00:00Z",
                                "thumbnails": {"high": {"url": "https://img.example/1.jpg"}},
                            },
                            "statistics": {"viewCount": "142500"},
                        }
                    ]
                },
            ),
        ]

        execute_idea_reference_run(str(run.id))
        run.refresh_from_db()
        self.assertEqual(run.status, AutomationRun.Status.SUCCEEDED)
        self.assertEqual(IdeaReference.objects.filter(idea=self.idea).count(), 1)
        ref = IdeaReference.objects.get(idea=self.idea)
        self.assertEqual(ref.title, "Softbox vs Key Light & Fill")
        self.assertEqual(ref.view_count, 142500)

        done_resp = self.client.get(status_url, HTTP_HX_REQUEST="true")
        self.assertEqual(done_resp.status_code, 200)
        self.assertNotContains(done_resp, 'hx-trigger="every 2s"')
        self.assertContains(done_resp, "Softbox vs Key Light &amp; Fill")
        self.assertContains(done_resp, "142,500 views")

    @patch("apps.automations.adapters.httpx.get")
    def test_poll_settled_idea_references_respects_settle_window_and_stage(self, mock_get):
        ExternalIntegration.objects.create(
            organization=self.org, provider="youtube_data", credentials={"api_key": "yt-key"}
        )
        WorkspaceSetting.objects.create(workspace=self.ws, key="workflows.idea_refs.auto_enabled", value=True)
        WorkspaceSetting.objects.create(workspace=self.ws, key="workflows.idea_refs.settle_minutes", value=60)

        now = timezone.now()
        # Too recent (< 60m)
        Idea.objects.filter(id=self.idea.id).update(updated_at=now - timedelta(minutes=20))
        res1 = poll_settled_ideas_for_all_workspaces(now=now)
        self.assertEqual(res1["ideas_processed"], 0)

        # In another column ("In Progress") -> skipped even if old
        other_idea = Idea.objects.create(workspace=self.ws, group=self.other_group, title="Already moving")
        Idea.objects.filter(id=other_idea.id).update(updated_at=now - timedelta(minutes=120))

        # Settled in "Idea" column -> processed
        Idea.objects.filter(id=self.idea.id).update(updated_at=now - timedelta(minutes=75))
        mock_get.side_effect = [
            _mock_http_response(
                200,
                {"items": [{"id": {"videoId": "abc12345678"}, "snippet": {"title": "Ref One", "channelTitle": "Ch"}}]},
            ),
            _mock_http_response(200, {"items": []}),
        ]
        res2 = poll_settled_ideas_for_all_workspaces(now=now)
        self.assertEqual(res2["ideas_processed"], 1)
        self.assertEqual(res2["runs_succeeded"], 1)
        self.assertEqual(IdeaReference.objects.filter(idea=self.idea).count(), 1)

        # Second poll skips because Idea now has references
        res3 = poll_settled_ideas_for_all_workspaces(now=now)
        self.assertEqual(res3["ideas_processed"], 0)


class WeeklyIdeaDiscoveryTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Disc Org")
        self.ws = Workspace.objects.create(organization=self.org, name="Disc WS")
        self.owner = User.objects.create_user(email="disc@test.com", password="pw", tos_accepted_at=timezone.now())
        OrgMembership.objects.create(user=self.owner, organization=self.org, org_role=OrgMembership.OrgRole.OWNER)
        WorkspaceMembership.objects.create(
            user=self.owner, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )
        self.backlog = IdeaGroup.objects.create(workspace=self.ws, name="Backlog", position=0)
        self.client.force_login(self.owner)

    @override_settings(YOUTUBE_DATA_API_KEY="")
    def test_discovery_412_when_no_youtube_or_feeds_and_rss_fallback_works(self):
        discover_url = reverse("composer:idea_discover", kwargs={"workspace_id": self.ws.id})
        resp_412 = self.client.post(discover_url, HTTP_HX_REQUEST="true")
        self.assertEqual(resp_412.status_code, 412)

        # Add an RSS feed -> 0-key fallback succeeds
        Feed.objects.create(workspace=self.ws, name="Creator Blog", url="https://example.com/feed.xml")
        rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><title>Creator Blog</title><link>https://example.com</link>
        <item><title>Hook Structure Guide</title><link>https://example.com/hook-guide</link></item>
        <item><title>Lighting for Small Rooms</title><link>https://example.com/lighting</link></item>
        </channel></rss>"""

        with patch(
            "apps.composer.views._safe_fetch_feed",
            return_value=(_mock_http_response(200, content=rss_xml), "https://example.com/feed.xml"),
        ):
            resp_ok = self.client.post(discover_url, HTTP_HX_REQUEST="true")

        self.assertEqual(resp_ok.status_code, 200)
        self.assertEqual(resp_ok.headers.get("HX-Trigger"), "ideaChanged")
        suggested = IdeaGroup.objects.get(workspace=self.ws, name="Suggested")
        self.assertEqual(Idea.objects.filter(workspace=self.ws, group=suggested).count(), 2)
        first = Idea.objects.get(workspace=self.ws, title="Hook Structure Guide")
        self.assertIn("## Why now", first.description)
        self.assertIn("Source: https://example.com/hook-guide", first.description)

    @patch("apps.automations.adapters.httpx.get")
    def test_youtube_discovery_deduplicates_and_caps_at_5(self, mock_get):
        ExternalIntegration.objects.create(
            organization=self.org, provider="youtube_data", credentials={"api_key": "yt-key"}
        )
        WorkspaceSetting.objects.create(
            workspace=self.ws, key="workflows.discovery.niche_queries", value=["video editing"]
        )
        Idea.objects.create(
            workspace=self.ws,
            group=self.backlog,
            title="Existing Video Title",
            description="Notes\nSource: https://www.youtube.com/watch?v=dupurl00001",
        )

        items = [
            {"id": {"videoId": "newvid00001"}, "snippet": {"title": "existing   video title", "channelTitle": "A"}},
            {"id": {"videoId": "dupurl00001"}, "snippet": {"title": "Different Title Same URL", "channelTitle": "B"}},
        ] + [
            {"id": {"videoId": f"fresh00000{i}"}, "snippet": {"title": f"Fresh Idea {i}", "channelTitle": "C"}}
            for i in range(7)
        ]

        mock_get.side_effect = [
            _mock_http_response(200, {"items": items}),
            _mock_http_response(200, {"items": []}),
        ]

        run, created = run_weekly_idea_discovery_for_workspace(self.ws)
        self.assertEqual(run.status, AutomationRun.Status.SUCCEEDED)
        self.assertEqual(len(created), 5)
        titles = [c.title for c in created]
        self.assertNotIn("existing video title", [t.lower() for t in titles])
        self.assertNotIn("Different Title Same URL", titles)

    def test_scheduled_weekly_discovery_respects_6_day_cooldown(self):
        WorkspaceSetting.objects.create(workspace=self.ws, key="workflows.discovery.enabled", value=True)
        Feed.objects.create(workspace=self.ws, name="Blog", url="https://example.com/rss")
        rss_xml = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>B</title>
        <item><title>Weekly Idea</title><link>https://example.com/1</link></item></channel></rss>"""

        with patch(
            "apps.composer.views._safe_fetch_feed",
            return_value=(_mock_http_response(200, content=rss_xml), "https://example.com/rss"),
        ):
            r1 = run_due_weekly_discoveries()
            self.assertEqual(r1["workspaces_checked"], 1)
            self.assertEqual(r1["ideas_created"], 1)
            r2 = run_due_weekly_discoveries()
            self.assertEqual(r2["workspaces_checked"], 0)


class WeeklyAnalyticsDigestTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Digest Org")
        self.ws = Workspace.objects.create(organization=self.org, name="Digest WS")
        self.owner = User.objects.create_user(email="digest@test.com", password="pw", tos_accepted_at=timezone.now())
        OrgMembership.objects.create(user=self.owner, organization=self.org, org_role=OrgMembership.OrgRole.OWNER)
        WorkspaceMembership.objects.create(
            user=self.owner, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )
        self.account = SocialAccount.objects.create(
            workspace=self.ws,
            platform="youtube",
            account_platform_id="yt-acct-1",
            account_name="Creator Channel",
        )
        self.cat_edu = ContentCategory.objects.create(workspace=self.ws, name="Educational")
        self.cat_promo = ContentCategory.objects.create(workspace=self.ws, name="Promo")
        self.client.force_login(self.owner)

    def test_deterministic_digest_aggregates_deltas_ranks_and_comments(self):
        today = timezone.localdate()
        # Account snapshots: 2000 current views vs 1000 previous views (+100%)
        AccountInsightsSnapshot.objects.create(
            social_account=self.account, metric_key="views", date=today - timedelta(days=1), value=2000
        )
        AccountInsightsSnapshot.objects.create(
            social_account=self.account, metric_key="views", date=today - timedelta(days=9), value=1000
        )

        # Posts for ranking & cohorts
        for idx, (title, cat, views) in enumerate(
            [
                ("Winner Post", self.cat_edu, 1500),
                ("Solid Post", self.cat_edu, 800),
                ("Mid Post", self.cat_promo, 400),
                ("Low Post", self.cat_promo, 50),
            ]
        ):
            post = Post.objects.create(workspace=self.ws, author=self.owner, title=title, category=cat)
            pp = PlatformPost.objects.create(
                post=post,
                social_account=self.account,
                status=PlatformPost.Status.PUBLISHED,
                published_at=timezone.now() - timedelta(days=2),
                platform_post_id=f"vid-{idx}",
            )
            PostInsightsSnapshot.objects.create(platform_post=pp, metric_key="views", date=today, value=views)

        # Comments for deterministic question & sentiment extraction
        InboxMessage.objects.create(
            workspace=self.ws,
            social_account=self.account,
            platform_message_id="c1",
            message_type=InboxMessage.MessageType.COMMENT,
            sender_name="Viewer A",
            body="Love this! What lens did you use?",
            received_at=timezone.now() - timedelta(days=1),
        )
        InboxMessage.objects.create(
            workspace=self.ws,
            social_account=self.account,
            platform_message_id="c2",
            message_type=InboxMessage.MessageType.COMMENT,
            sender_name="Viewer B",
            body="Great breakdown, thanks!",
            received_at=timezone.now() - timedelta(days=1),
        )

        _start, _end, summary = build_weekly_digest_summary(self.ws, period_end=today)
        self.assertEqual(summary["totals"]["views"]["current"], 2000.0)
        self.assertEqual(summary["totals"]["views"]["previous"], 1000.0)
        self.assertEqual(summary["totals"]["views"]["delta_pct"], 100.0)
        self.assertEqual(summary["top_posts"][0]["title"], "Winner Post")
        self.assertEqual(summary["bottom_posts"][0]["title"], "Low Post")
        self.assertEqual(summary["category_cohorts"][0]["category"], "Educational")
        self.assertEqual(summary["comment_insights"]["comment_count"], 2)
        self.assertEqual(summary["comment_insights"]["sentiment"], "positive")
        self.assertEqual(
            summary["comment_insights"]["viewer_questions"][0]["question"],
            "Love this! What lens did you use?",
        )

    @patch("apps.automations.adapters.httpx.post")
    def test_generate_digest_endpoint_llm_upgrade_and_notification(self, mock_post):
        ExternalIntegration.objects.create(
            organization=self.org,
            provider="llm",
            credentials={"provider": "openai", "api_key": "sk-test", "model": "gpt-4o-mini"},
        )
        mock_post.return_value = _mock_http_response(
            200,
            {"choices": [{"message": {"content": "Views doubled this week led by Winner Post."}}]},
        )

        gen_url = reverse("analytics:generate_digest", kwargs={"workspace_id": self.ws.id})
        resp = self.client.post(gen_url, HTTP_HX_REQUEST="true")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Views doubled this week led by Winner Post.")

        digest = WeeklyDigest.objects.get(workspace=self.ws)
        self.assertEqual(digest.ai_narrative, "Views doubled this week led by Winner Post.")
        self.assertTrue(Notification.objects.filter(user=self.owner, event_type=EventType.REPORT_GENERATED).exists())

    def test_scheduled_digest_respects_6_day_cooldown(self):
        WorkspaceSetting.objects.create(workspace=self.ws, key="workflows.weekly_digest.enabled", value=True)
        r1 = run_due_weekly_digests()
        self.assertEqual(r1["digests_created"], 1)
        r2 = run_due_weekly_digests()
        self.assertEqual(r2["digests_created"], 0)
        # Verify manual fallback when no LLM key configured leaves ai_narrative empty
        digest, _run = generate_weekly_digest_for_workspace(self.ws, notify_users=False)
        self.assertEqual(digest.ai_narrative, "")

    @patch("apps.automations.adapters.httpx.post")
    def test_llm_transient_failure_still_saves_deterministic_digest(self, mock_post):
        ExternalIntegration.objects.create(
            organization=self.org,
            provider="llm",
            credentials={"provider": "anthropic", "api_key": "sk-ant"},
        )
        mock_post.return_value = _mock_http_response(503, {"error": {"message": "overloaded"}})
        digest, run = generate_weekly_digest_for_workspace(self.ws, notify_users=False)
        self.assertEqual(run.status, AutomationRun.Status.SUCCEEDED)
        self.assertEqual(digest.ai_narrative, "")
        self.assertIn("ai_error", digest.summary_json)

    @patch("apps.automations.adapters.httpx.get")
    def test_tiktok_research_adapter_fallback_for_idea_references(self, mock_get):
        ExternalIntegration.objects.create(
            organization=self.org,
            provider="tiktok_research",
            credentials={"provider": "tikhub", "api_key": "th-token"},
        )
        group = IdeaGroup.objects.create(workspace=self.ws, name="Idea", position=0)
        idea = Idea.objects.create(workspace=self.ws, group=group, title="Quick desk tour")
        mock_get.return_value = _mock_http_response(
            200,
            {
                "data": {
                    "item_list": [
                        {
                            "desc": "Minimal Desk Tour",
                            "share_url": "https://www.tiktok.com/@creator/video/123",
                            "author": {"nickname": "DeskPro"},
                            "statistics": {"play_count": 88000},
                        }
                    ]
                }
            },
        )
        from apps.automations.services import lookup_competitor_references_for_idea

        refs = lookup_competitor_references_for_idea(idea)
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0].platform, "tiktok")
        self.assertEqual(refs[0].view_count, 88000)

    @patch("apps.automations.adapters.httpx.get")
    def test_studio_worker_executes_queued_idea_reference_task_in_general_lane(self, mock_get):
        from apps.automations.tasks import run_idea_reference_lookup_task
        from apps.common.worker import StudioWorker

        ExternalIntegration.objects.create(
            organization=self.org,
            provider="youtube_data",
            credentials={"api_key": "yt-worker-key"},
        )
        group = IdeaGroup.objects.create(workspace=self.ws, name="Idea", position=0)
        idea = Idea.objects.create(workspace=self.ws, group=group, title="Worker test idea")
        run = AutomationRun.objects.create(
            workspace=self.ws,
            workflow_key="idea_reference_lookup",
            target_id=str(idea.id),
            status=AutomationRun.Status.QUEUED,
        )
        run_idea_reference_lookup_task(str(run.id))
        Task.objects.exclude(task_name="apps.automations.tasks.run_idea_reference_lookup_task").update(
            run_at=timezone.now() + timedelta(hours=1)
        )

        mock_get.side_effect = [
            _mock_http_response(
                200, {"items": [{"id": {"videoId": "wrk12345678"}, "snippet": {"title": "Worker Ref"}}]}
            ),
            _mock_http_response(200, {"items": []}),
        ]

        worker = StudioWorker()
        claimed = worker._claim("general")
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed.task_name, "apps.automations.tasks.run_idea_reference_lookup_task")
        worker._execute("general", claimed)

        run.refresh_from_db()
        self.assertEqual(run.status, AutomationRun.Status.SUCCEEDED)
        self.assertEqual(IdeaReference.objects.filter(idea=idea).count(), 1)
