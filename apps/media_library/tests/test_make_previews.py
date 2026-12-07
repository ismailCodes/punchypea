import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import User
from apps.composer.models import PlatformPost, Post, PostMedia
from apps.media_library.models import MediaAsset
from apps.organizations.models import Organization
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace


class MakePreviewsCommandTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="media@example.com",
            password="testpass123",
            tos_accepted_at=timezone.now(),
        )
        self.org = Organization.objects.create(name="Org")
        self.ws = Workspace.objects.create(organization=self.org, name="WS")
        self.account = SocialAccount.objects.create(
            workspace=self.ws,
            platform="youtube",
            account_platform_id="UC999",
            account_name="YT",
        )

    def test_preview_url_prefers_preview_copy_and_command_prunes_stale(self):
        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            video_file = SimpleUploadedFile("clip.mp4", b"video-bytes", content_type="video/mp4")
            asset = MediaAsset.objects.create(
                organization=self.org,
                workspace=self.ws,
                uploaded_by=self.user,
                media_type=MediaAsset.MediaType.VIDEO,
                file=video_file,
                filename="clip.mp4",
                mime_type="video/mp4",
                file_size=11,
            )
            post = Post.objects.create(workspace=self.ws, author=self.user, caption="Pending")
            PostMedia.objects.create(post=post, media_asset=asset, position=0)
            pp = PlatformPost.objects.create(
                post=post, social_account=self.account, status=PlatformPost.Status.PENDING_REVIEW
            )

            # Before preview exists, preview_url falls back to original file URL
            self.assertEqual(asset.preview_url, asset.file.url)

            # Stale preview in previews/ is pruned, pending asset gets transcoded via ffmpeg
            stale = Path(media_root) / "media_library" / "previews" / "stale-id.mp4"
            stale.parent.mkdir(parents=True, exist_ok=True)
            stale.write_bytes(b"old")

            def fake_ffmpeg(cmd, **_kwargs):
                Path(cmd[-1]).write_bytes(b"720p-preview")
                res = MagicMock()
                res.returncode = 0
                return res

            with patch("apps.media_library.management.commands.make_previews.subprocess.run", side_effect=fake_ffmpeg):
                call_command("make_previews")

            self.assertFalse(stale.exists())
            self.assertTrue(asset.file.storage.exists(asset.preview_name))
            self.assertIn("media_library/previews/", asset.preview_url)

            # Once approved, next run prunes the review copy
            pp.status = PlatformPost.Status.APPROVED
            pp.save(update_fields=["status"])
            call_command("make_previews")
            self.assertFalse(asset.file.storage.exists(asset.preview_name))
