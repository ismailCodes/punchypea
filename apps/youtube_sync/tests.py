from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.composer.models import PlatformPost, Post
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.organizations.models import Organization
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace
from apps.youtube_sync.models import YouTubeSchedule
from providers.exceptions import PublishError
from providers.types import MediaType, PostType, PublishContent
from providers.youtube import YouTubeProvider


class YouTubeSyncTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="yt@example.com",
            password="testpass123",
            tos_accepted_at=timezone.now(),
        )
        self.org = Organization.objects.create(name="Org")
        self.ws = Workspace.objects.create(organization=self.org, name="Channel WS", timezone="UTC")
        OrgMembership.objects.create(user=self.user, organization=self.org, org_role=OrgMembership.OrgRole.OWNER)
        WorkspaceMembership.objects.create(
            user=self.user, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )
        self.account = SocialAccount.objects.create(
            workspace=self.ws,
            platform="youtube",
            account_platform_id="UC123",
            account_name="Creator Channel",
            connection_status=SocialAccount.ConnectionStatus.CONNECTED,
        )
        self.post = Post.objects.create(workspace=self.ws, author=self.user, title="Scheduled Episode", caption="Desc")
        self.pp = PlatformPost.objects.create(
            post=self.post,
            social_account=self.account,
            status=PlatformPost.Status.PUBLISHED,
            platform_post_id="vid-abc",
        )

    def test_sync_command_mirrors_private_publish_at_and_live_transition(self):
        future = (timezone.now() + timedelta(days=3)).replace(microsecond=0)
        resp_scheduled = MagicMock()
        resp_scheduled.json.return_value = {
            "items": [{"id": "vid-abc", "status": {"privacyStatus": "private", "publishAt": future.isoformat()}}]
        }
        with (
            patch(
                "apps.youtube_sync.management.commands.sync_youtube_schedule._provider_and_access_token",
                return_value=(None, "tok"),
            ),
            patch("apps.youtube_sync.management.commands.sync_youtube_schedule.httpx.get", return_value=resp_scheduled),
        ):
            call_command("sync_youtube_schedule")

        sched = YouTubeSchedule.objects.get(platform_post=self.pp)
        self.assertTrue(sched.is_scheduled)
        self.assertEqual(sched.privacy, "private")
        self.assertEqual(sched.publish_at, future)

        # Going public clears YouTube's publishAt; live_at preserves the original go-live date
        resp_public = MagicMock()
        resp_public.json.return_value = {"items": [{"id": "vid-abc", "status": {"privacyStatus": "public"}}]}
        with (
            patch(
                "apps.youtube_sync.management.commands.sync_youtube_schedule._provider_and_access_token",
                return_value=(None, "tok"),
            ),
            patch("apps.youtube_sync.management.commands.sync_youtube_schedule.httpx.get", return_value=resp_public),
        ):
            call_command("sync_youtube_schedule")

        sched.refresh_from_db()
        self.assertFalse(sched.is_scheduled)
        self.assertEqual(sched.privacy, "public")
        self.assertIsNone(sched.publish_at)
        self.assertEqual(sched.live_at, future)

    def test_youtube_scheduled_post_renders_in_queue_and_not_sent(self):
        future = datetime(2027, 1, 15, 14, 0, tzinfo=UTC)
        YouTubeSchedule.objects.create(platform_post=self.pp, privacy="private", publish_at=future)
        self.client.force_login(self.user)

        queue_resp = self.client.get(reverse("calendar:publish_tab_queue", kwargs={"workspace_id": self.ws.id}))
        self.assertEqual(queue_resp.status_code, 200)
        self.assertContains(queue_resp, "YouTube scheduled")
        self.assertContains(queue_resp, "Scheduled Episode")

        sent_resp = self.client.get(reverse("calendar:publish_tab_sent", kwargs={"workspace_id": self.ws.id}))
        self.assertEqual(sent_resp.status_code, 200)
        self.assertNotContains(sent_resp, "Scheduled Episode")

    def test_youtube_default_category_id_setting_is_used(self):
        provider = YouTubeProvider()
        content = PublishContent(
            text="hello",
            title="T",
            post_type=PostType.VIDEO,
            media_types=[MediaType.MP4],
        )
        mock_init = MagicMock()
        mock_init.headers = {}
        with (
            override_settings(YOUTUBE_DEFAULT_CATEGORY_ID="26"),
            patch.object(provider, "_request", return_value=mock_init) as req_mock,
            self.assertRaises(PublishError),
        ):
            provider.publish_post("tok", content)
        sent_meta = req_mock.call_args.kwargs["json"]
        self.assertEqual(sent_meta["snippet"]["categoryId"], "26")
