from pathlib import Path

from django.contrib.sessions.middleware import SessionMiddleware
from django.test import RequestFactory
from django.urls import reverse

from apps.composer.views import preview
from apps.social_accounts.models import SocialAccount

from .test_unsplash import ComposerTestCase


class ComposerPreviewTests(ComposerTestCase):
    def setUp(self):
        super().setUp()
        self.factory = RequestFactory()
        self.preview_url = reverse("composer:preview", kwargs={"workspace_id": self.workspace.id})
        self.account = SocialAccount.objects.create(
            workspace=self.workspace,
            platform="facebook",
            account_platform_id="facebook-page-1",
            account_name="Facebook Page",
        )

    def _preview_post(self, data):
        request = self.factory.post(self.preview_url, data)
        request.user = self.user
        SessionMiddleware(lambda req: None).process_request(request)
        request.session.save()
        return preview(request, self.workspace.id)

    def test_compose_page_posts_live_preview_form_data(self):
        template = Path("templates/composer/compose.html").read_text()

        self.assertIn("hx-post=\"{% url 'composer:preview' workspace_id=workspace.id %}\"", template)
        self.assertNotIn("hx-get=\"{% url 'composer:preview' workspace_id=workspace.id %}\"", template)

    def test_preview_accepts_large_caption_in_post_body(self):
        caption = "Long preview caption. " * 300

        response = self._preview_post(
            {
                "title": "Preview title",
                "caption": caption,
                "selected_accounts": str(self.account.id),
            },
        )

        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("Facebook Page", content)
        self.assertIn("6600/63206", content)
        self.assertIn("Long preview caption. Long preview caption.", content)

    def test_preview_rejects_get_requests(self):
        response = self.client.get(
            self.preview_url,
            {
                "caption": "This belongs in the request body.",
                "selected_accounts": str(self.account.id),
            },
        )

        self.assertEqual(response.status_code, 405)

    def test_preview_uses_720p_preview_and_exposes_original_for_video(self):
        import tempfile

        from django.core.files.base import ContentFile
        from django.test import override_settings

        from apps.composer.models import Post, PostMedia
        from apps.media_library.models import MediaAsset

        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            video = MediaAsset.objects.create(
                organization=self.org,
                workspace=self.workspace,
                uploaded_by=self.user,
                file=ContentFile(b"orig-video", name="clip.mp4"),
                filename="clip.mp4",
                media_type=MediaAsset.MediaType.VIDEO,
                mime_type="video/mp4",
                file_size=10,
            )
            video.file.storage.save(video.preview_name, ContentFile(b"720p-video"))
            post = Post.objects.create(workspace=self.workspace, author=self.user, caption="Video preview")
            PostMedia.objects.create(post=post, media_asset=video, position=0)

            response = self._preview_post(
                {
                    "caption": "Video preview",
                    "selected_accounts": str(self.account.id),
                    "_autosave_post_id": str(post.id),
                }
            )
            self.assertEqual(response.status_code, 200)
            html = response.content.decode()
            self.assertIn(f'src="{video.preview_url}#t=0.5"', html)
            self.assertIn(f'data-preview-url="{video.preview_url}"', html)
            self.assertIn(f'data-original-url="{video.original_url}"', html)
            self.assertIn('data-has-preview="true"', html)
