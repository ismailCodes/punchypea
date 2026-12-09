import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.accounts.models import User
from apps.boards.models import Board, BoardItem
from apps.boards.services.templates_catalog import create_board_from_template
from apps.composer.models import Idea, IdeaMedia, Post
from apps.media_library.services import create_asset
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.organizations.models import Organization
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace


def _make_sample_png_bytes() -> bytes:
    img = Image.new("RGB", (60, 60), (33, 52, 72))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class TemplatesAndHandoffTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Org")
        self.ws = Workspace.objects.create(organization=self.org, name="WS")
        self.user = User.objects.create_user(
            email="director@example.com", password="pass", tos_accepted_at=timezone.now()
        )
        OrgMembership.objects.create(user=self.user, organization=self.org, org_role=OrgMembership.OrgRole.OWNER)
        WorkspaceMembership.objects.create(
            user=self.user, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )
        self.account = SocialAccount.objects.create(
            workspace=self.ws,
            platform="youtube",
            account_platform_id="yt-1",
            account_name="Main Channel",
            connection_status=SocialAccount.ConnectionStatus.CONNECTED,
        )
        self.client.force_login(self.user)

    def test_youtube_preproduction_template_seeds_columns_subboards_and_edges(self):
        board = create_board_from_template(
            workspace=self.ws,
            user=self.user,
            template_key="youtube_preproduction",
            title="Creative Process Video",
        )
        columns = list(board.items.filter(kind=BoardItem.Kind.COLUMN))
        self.assertEqual(len(columns), 5)
        self.assertEqual(board.edges.count(), 4)
        subboards = list(board.subboards.all())
        self.assertEqual({sb.title for sb in subboards}, {"Moodboard", "Shot List"})

        moodboard = next(sb for sb in subboards if sb.title == "Moodboard")
        self.assertGreaterEqual(moodboard.items.filter(kind=BoardItem.Kind.SHOT_REF).count(), 2)
        self.assertEqual(moodboard.edges.count(), 1)

        shot_list = next(sb for sb in subboards if sb.title == "Shot List")
        self.assertEqual(shot_list.items.filter(kind=BoardItem.Kind.COLUMN).count(), 3)

    def test_idea_open_canvas_roundtrip_seeds_idea_and_promotes_to_post(self):
        uploaded = SimpleUploadedFile("ref.png", _make_sample_png_bytes(), content_type="image/png")
        asset = create_asset(self.org, self.ws, uploaded, self.user, title="Reference Still")

        idea = Idea.objects.create(
            workspace=self.ws,
            author=self.user,
            title="3 Steps to Cinematic Ideas",
            description="Start by answering a simple curiosity question, then build a Moodboard.",
            tags=["filmmaking", "workflow"],
        )
        IdeaMedia.objects.create(idea=idea, media_asset=asset, position=0)

        # First open seeds a new Board
        open_url = reverse("boards:idea_open_canvas", kwargs={"workspace_id": self.ws.id, "idea_id": idea.id})
        r1 = self.client.get(open_url)
        self.assertEqual(r1.status_code, 302)
        board = Board.objects.get(idea=idea, parent_board__isnull=True)
        self.assertIn(str(board.id), r1["Location"])
        seeded_item = board.items.filter(media_asset=asset).first()
        self.assertIsNotNone(seeded_item)
        self.assertEqual(seeded_item.kind, BoardItem.Kind.IMAGE)
        self.assertNotIn("palette", seeded_item.payload_json)
        self.assertNotIn("palette_named", seeded_item.payload_json)

        # Second open reuses the existing Board idempotently
        r2 = self.client.get(open_url)
        self.assertEqual(r2.status_code, 302)
        self.assertEqual(Board.objects.filter(idea=idea, parent_board__isnull=True).count(), 1)

        # Snapshot export returns full JSON
        snap_resp = self.client.get(
            reverse("boards:board_snapshot", kwargs={"workspace_id": self.ws.id, "board_id": board.id})
        )
        self.assertEqual(snap_resp.status_code, 200)
        snap = snap_resp.json()
        self.assertEqual(snap["board"]["title"], "3 Steps to Cinematic Ideas")
        self.assertGreaterEqual(len(snap["items"]), 5)
        self.assertEqual(len(snap["edges"]), 4)

        # Promote board to Composer Post
        promote_url = reverse("boards:promote_to_post", kwargs={"workspace_id": self.ws.id, "board_id": board.id})
        prom_resp = self.client.post(promote_url, {}, content_type="application/json")
        self.assertEqual(prom_resp.status_code, 200)
        pdata = prom_resp.json()
        self.assertTrue(pdata["ok"])
        post = Post.objects.get(id=pdata["post_id"])
        self.assertEqual(post.title, "3 Steps to Cinematic Ideas")
        self.assertEqual(post.tags, ["filmmaking", "workflow"])
        self.assertIn("simple curiosity question", post.caption)
        self.assertEqual(post.media_attachments.count(), 1)
        self.assertEqual(post.platform_posts.count(), 1)
        idea.refresh_from_db()
        self.assertEqual(idea.post_id, post.id)
