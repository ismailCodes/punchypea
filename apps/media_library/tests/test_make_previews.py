import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from background_task.models import Task
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escapejs

from apps.accounts.models import User
from apps.composer.models import PlatformPost, Post, PostMedia
from apps.media_library.models import MediaAsset
from apps.media_library.services import delete_asset, generate_video_preview
from apps.media_library.tasks import generate_video_preview_task, process_media_asset
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.organizations.models import Organization
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace


def _fake_ffmpeg_success(cmd, **_kwargs):
    Path(cmd[-1]).write_bytes(b"720p-preview-bytes")
    res = MagicMock()
    res.returncode = 0
    res.stderr = ""
    return res


class MakePreviewsCommandTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="media@example.com",
            password="testpass123",
            tos_accepted_at=timezone.now(),
        )
        # accounts.signals auto-provisions a default org + workspace for new users;
        # keep a single OrgMembership so RBACMiddleware resolves self.org deterministically.
        membership = OrgMembership.objects.filter(user=self.user).select_related("organization").first()
        if membership is not None:
            self.org = membership.organization
            self.ws = Workspace.objects.filter(organization=self.org).first() or Workspace.objects.create(
                organization=self.org, name="WS"
            )
            if not WorkspaceMembership.objects.filter(user=self.user, workspace=self.ws).exists():
                WorkspaceMembership.objects.create(
                    user=self.user,
                    workspace=self.ws,
                    workspace_role=WorkspaceMembership.WorkspaceRole.OWNER,
                )
        else:
            self.org = Organization.objects.create(name="Org")
            self.ws = Workspace.objects.create(organization=self.org, name="WS")
            OrgMembership.objects.create(user=self.user, organization=self.org, org_role=OrgMembership.OrgRole.OWNER)
            WorkspaceMembership.objects.create(
                user=self.user,
                workspace=self.ws,
                workspace_role=WorkspaceMembership.WorkspaceRole.OWNER,
            )
        self.account = SocialAccount.objects.create(
            workspace=self.ws,
            platform="youtube",
            account_platform_id="UC999",
            account_name="YT",
        )

    def _create_video_asset(self, filename="clip.mp4", *, workspace=None):
        video_file = SimpleUploadedFile(filename, b"original-video-bytes", content_type="video/mp4")
        return MediaAsset.objects.create(
            organization=self.org,
            workspace=workspace,
            uploaded_by=self.user,
            media_type=MediaAsset.MediaType.VIDEO,
            file=video_file,
            filename=filename,
            mime_type="video/mp4",
            file_size=20,
        )

    def test_preview_url_prefers_preview_copy_and_preserves_active_library_previews(self):
        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            asset = self._create_video_asset(workspace=self.ws)
            post = Post.objects.create(workspace=self.ws, author=self.user, caption="Pending")
            PostMedia.objects.create(post=post, media_asset=asset, position=0)
            pp = PlatformPost.objects.create(
                post=post, social_account=self.account, status=PlatformPost.Status.PENDING_REVIEW
            )

            # Before preview exists, preview_url falls back to original file URL
            self.assertFalse(asset.has_preview)
            self.assertEqual(asset.preview_url, asset.original_url)
            self.assertEqual(asset.preview_url, asset.file.url)

            # Orphaned preview in previews/ is pruned, active asset gets transcoded via ffmpeg
            orphaned = Path(media_root) / "media_library" / "previews" / "orphaned-id.mp4"
            orphaned.parent.mkdir(parents=True, exist_ok=True)
            orphaned.write_bytes(b"old")

            with patch("apps.media_library.services.subprocess.run", side_effect=_fake_ffmpeg_success):
                call_command("make_previews")

            self.assertFalse(orphaned.exists())
            self.assertTrue(asset.has_preview)
            self.assertTrue(asset.file.storage.exists(asset.preview_name))
            self.assertIn("media_library/previews/", asset.preview_url)
            self.assertEqual(asset.original_url, asset.file.url)
            self.assertGreater(asset.preview_size, 0)
            self.assertTrue(asset.preview_size_display)

            # Approving the post MUST keep the 720p preview for library/composer/analytics playback
            pp.status = PlatformPost.Status.APPROVED
            pp.save(update_fields=["status"])
            call_command("make_previews")
            self.assertTrue(asset.file.storage.exists(asset.preview_name))

            # Deleting the MediaAsset removes its preview copy
            delete_asset(asset)
            self.assertFalse((Path(media_root) / asset.preview_name).exists())

    def test_generate_video_preview_handles_missing_ffmpeg_without_crashing(self):
        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            asset = self._create_video_asset(workspace=self.ws)
            with patch("apps.media_library.services.subprocess.run", side_effect=FileNotFoundError("ffmpeg")):
                ok = generate_video_preview(asset)
            self.assertFalse(ok)
            self.assertFalse(asset.has_preview)
            self.assertEqual(asset.preview_url, asset.original_url)

    def test_process_media_asset_generates_720p_preview_automatically(self):
        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            asset = self._create_video_asset(workspace=self.ws)
            with (
                patch(
                    "apps.media_library.tasks.extract_video_metadata",
                    return_value={"width": 1920, "height": 1080, "duration_seconds": 12.0},
                ),
                patch("apps.media_library.tasks.generate_video_thumbnail", return_value=None),
                patch("apps.media_library.services.subprocess.run", side_effect=_fake_ffmpeg_success),
            ):
                process_media_asset.now(str(asset.id))

            asset.refresh_from_db()
            self.assertEqual(asset.processing_status, MediaAsset.ProcessingStatus.COMPLETED)
            self.assertTrue(asset.has_preview)
            self.assertIn("media_library/previews/", asset.preview_url)

    def test_process_media_asset_completes_even_when_ffmpeg_missing(self):
        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            asset = self._create_video_asset(workspace=self.ws)
            with (
                patch("apps.media_library.services.subprocess.run", side_effect=FileNotFoundError("ffmpeg")),
                patch("apps.media_library.tasks.extract_video_metadata", return_value={}),
                patch("apps.media_library.tasks.generate_video_thumbnail", return_value=None),
            ):
                process_media_asset.now(str(asset.id))

            asset.refresh_from_db()
            self.assertEqual(asset.processing_status, MediaAsset.ProcessingStatus.COMPLETED)
            self.assertFalse(asset.has_preview)
            self.assertEqual(asset.preview_url, asset.original_url)

    def test_preview_proxy_endpoint_status_and_deduplicated_queueing(self):
        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            asset = self._create_video_asset(workspace=self.ws)
            self.client.force_login(self.user)
            url = reverse(
                "media_library:asset_preview_proxy",
                kwargs={"workspace_id": self.ws.id, "asset_id": asset.id},
            )

            # GET before preview exists
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertEqual(data["status"], "pending")
            self.assertFalse(data["has_preview"])
            self.assertEqual(data["preview_url"], asset.original_url)
            self.assertEqual(data["original_url"], asset.original_url)

            # POST queues background task once (subsequent POSTs deduplicate)
            resp_post = self.client.post(url)
            self.assertEqual(resp_post.status_code, 202)
            self.assertEqual(resp_post.json()["status"], "generating")
            self.client.post(url)
            self.assertEqual(
                Task.objects.filter(
                    task_name="apps.media_library.tasks.generate_video_preview_task",
                    task_params__contains=str(asset.id),
                ).count(),
                1,
            )

            # Execute task and verify GET reports ready with 720p URL
            with patch("apps.media_library.services.subprocess.run", side_effect=_fake_ffmpeg_success):
                generate_video_preview_task.now(str(asset.id))

            resp_ready = self.client.get(url)
            self.assertEqual(resp_ready.status_code, 200)
            ready_data = resp_ready.json()
            self.assertEqual(ready_data["status"], "ready")
            self.assertTrue(ready_data["has_preview"])
            self.assertIn("media_library/previews/", ready_data["preview_url"])
            self.assertEqual(ready_data["original_url"], asset.original_url)

    def test_shared_preview_proxy_endpoint_works_for_org_shared_assets(self):
        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            shared_asset = self._create_video_asset(filename="shared.mp4", workspace=None)
            self.client.force_login(self.user)
            session = self.client.session
            session["current_org_id"] = str(self.org.id)
            session.save()
            url = reverse(
                "media_library_org:shared_asset_preview_proxy",
                kwargs={"asset_id": shared_asset.id},
            )
            resp = self.client.post(url)
            self.assertEqual(resp.status_code, 202)
            with patch("apps.media_library.services.subprocess.run", side_effect=_fake_ffmpeg_success):
                generate_video_preview_task.now(str(shared_asset.id))
            resp_ready = self.client.get(url)
            self.assertEqual(resp_ready.status_code, 200)
            self.assertTrue(resp_ready.json()["has_preview"])

    def test_media_library_and_approval_templates_expose_720p_default_and_original_toggle(self):
        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            asset = self._create_video_asset(workspace=self.ws)
            with patch("apps.media_library.services.subprocess.run", side_effect=_fake_ffmpeg_success):
                generate_video_preview(asset)

            self.client.force_login(self.user)

            # 1. Media Library detail page
            detail_url = reverse(
                "media_library:asset_detail",
                kwargs={"workspace_id": self.ws.id, "asset_id": asset.id},
            )
            detail_html = self.client.get(detail_url).content.decode()
            self.assertIn(asset.preview_url, detail_html)
            self.assertIn(asset.original_url, detail_html)
            self.assertIn('data-quality-btn="720p"', detail_html)
            self.assertIn('data-quality-btn="original"', detail_html)
            self.assertIn(f'src="{asset.preview_url}"', detail_html)

            # 2. Media Library HTMX slide-over panel
            panel_html = self.client.get(detail_url, HTTP_HX_REQUEST="true").content.decode()
            self.assertIn(f'src="{asset.preview_url}"', panel_html)
            self.assertIn(asset.original_url, panel_html)
            self.assertIn('data-quality-btn="720p"', panel_html)

            # 3. Media Library video trimmer / edit page
            edit_url = reverse(
                "media_library:asset_edit",
                kwargs={"workspace_id": self.ws.id, "asset_id": asset.id},
            )
            edit_html = self.client.get(edit_url).content.decode()
            self.assertIn(f'src="{asset.preview_url}"', edit_html)
            self.assertIn(asset.original_url, edit_html)
            self.assertIn('data-quality-btn="720p"', edit_html)
            self.assertIn('data-quality-btn="original"', edit_html)

            # 4. Approvals queue row preview modal
            post = Post.objects.create(workspace=self.ws, author=self.user, caption="Needs approval")
            PostMedia.objects.create(post=post, media_asset=asset, position=0)
            PlatformPost.objects.create(
                post=post,
                social_account=self.account,
                status=PlatformPost.Status.PENDING_REVIEW,
            )
            approvals_url = reverse("calendar:publish_tab_approvals", kwargs={"workspace_id": self.ws.id})
            approvals_html = self.client.get(approvals_url).content.decode()
            self.assertIn(escapejs(asset.preview_url), approvals_html)
            self.assertIn(escapejs(asset.original_url), approvals_html)
            self.assertIn('data-quality-btn="720p"', approvals_html)
            self.assertIn('data-quality-btn="original"', approvals_html)
