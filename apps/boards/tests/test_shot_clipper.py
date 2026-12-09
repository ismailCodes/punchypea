import io
import json
from unittest.mock import patch

import httpx
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from PIL import Image

from apps.accounts.models import User
from apps.boards.models import Board, BoardItem, ShotInspiration
from apps.media_library.models import MediaAsset
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.organizations.models import Organization
from apps.workspaces.models import Workspace


def _make_sample_png_bytes() -> bytes:
    img = Image.new("RGB", (60, 60), (33, 52, 72))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class ShotClipperTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Org")
        self.ws = Workspace.objects.create(organization=self.org, name="WS")
        self.user = User.objects.create_user(
            email="creator@example.com", password="pass", tos_accepted_at=timezone.now()
        )
        OrgMembership.objects.create(user=self.user, organization=self.org, org_role=OrgMembership.OrgRole.OWNER)
        WorkspaceMembership.objects.create(
            user=self.user, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )
        self.board = Board.objects.create(workspace=self.ws, created_by=self.user, title="Moodboard")
        self.client.force_login(self.user)

    def test_extract_palette_route_is_removed(self):
        with self.assertRaises(NoReverseMatch):
            reverse(
                "boards:item_extract_palette",
                kwargs={"workspace_id": self.ws.id, "board_id": self.board.id, "item_id": self.board.id},
            )

    def test_clip_uploaded_frame_creates_asset_inspiration_and_shot_card(self):
        png_bytes = _make_sample_png_bytes()
        uploaded = SimpleUploadedFile("frame.png", png_bytes, content_type="image/png")
        clip_url = reverse("boards:shot_clip", kwargs={"workspace_id": self.ws.id})
        resp = self.client.post(
            clip_url,
            {
                "board_id": str(self.board.id),
                "file": uploaded,
                "title": "Screen Reflection Frame",
                "provider": "upload",
                "film_source": "Studio Test",
                "framing": "Medium Close-Up",
                "lighting": "Low-Key Practical",
                "lens": "35mm",
                "notes": "Replicate monitor bounce.",
            },
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertNotIn("palette", data)
        self.assertNotIn("palette", data["inspiration"])
        self.assertEqual(MediaAsset.objects.filter(workspace=self.ws).count(), 1)
        self.assertEqual(ShotInspiration.objects.filter(workspace=self.ws).count(), 1)
        inspiration = ShotInspiration.objects.get(id=data["inspiration"]["id"])
        self.assertEqual(inspiration.palette_json, [])
        item = BoardItem.objects.get(id=data["item"]["id"])
        self.assertEqual(item.kind, BoardItem.Kind.SHOT_REF)
        self.assertNotIn("palette", item.payload_json)
        self.assertNotIn("palette_named", item.payload_json)
        self.assertEqual(item.payload_json["meta"]["framing"], "Medium Close-Up")

    def test_manual_swatch_card_validates_and_normalizes_hex_colors(self):
        items_url = reverse("boards:item_create", kwargs={"workspace_id": self.ws.id, "board_id": self.board.id})
        resp = self.client.post(
            items_url,
            json.dumps(
                {
                    "kind": BoardItem.Kind.SWATCH,
                    "title": "Brand Accents",
                    "payload": {"colors": ["#0f172a", {"hex": "#4f46e5", "name": "Indigo"}, "#0F172A"]},
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 201)
        item_data = resp.json()["item"]
        self.assertEqual(item_data["kind"], BoardItem.Kind.SWATCH)
        self.assertEqual(
            item_data["payload"]["colors"],
            [
                {"hex": "#0F172A", "name": "#0F172A"},
                {"hex": "#4F46E5", "name": "Indigo"},
            ],
        )

        # Invalid hex code is rejected cleanly
        bad_resp = self.client.post(
            items_url,
            json.dumps({"kind": BoardItem.Kind.SWATCH, "payload": {"colors": ["not-a-hex"]}}),
            content_type="application/json",
        )
        self.assertEqual(bad_resp.status_code, 400)

        # Update validates hex colors too
        upd_url = reverse(
            "boards:item_update",
            kwargs={"workspace_id": self.ws.id, "board_id": self.board.id, "item_id": item_data["id"]},
        )
        bad_upd = self.client.patch(
            upd_url,
            json.dumps({"payload": {"colors": ["#123"]}}),
            content_type="application/json",
        )
        self.assertEqual(bad_upd.status_code, 400)

    def test_clip_rejects_ssrf_and_private_urls(self):
        clip_url = reverse("boards:shot_clip", kwargs={"workspace_id": self.ws.id})
        for bad_url in ("http://127.0.0.1:8080/secret.png", "file:///etc/passwd"):
            resp = self.client.post(
                clip_url,
                json.dumps({"board_id": str(self.board.id), "source_url": bad_url, "image_url": bad_url}),
                content_type="application/json",
            )
            self.assertEqual(resp.status_code, 400)

    @patch("apps.boards.services.shot_clipper.is_safe_url", return_value=True)
    @patch("apps.boards.services.shot_clipper.httpx.Client")
    def test_clip_gated_403_site_prompts_fallback_and_allows_metadata_only(self, mock_client_cls, _mock_safe):
        mock_resp = httpx.Response(403, headers={"content-type": "text/html"}, content=b"Forbidden")
        ctx = mock_client_cls.return_value.__enter__.return_value
        ctx.stream.return_value.__enter__.return_value = mock_resp

        clip_url = reverse("boards:shot_clip", kwargs={"workspace_id": self.ws.id})
        resp = self.client.post(
            clip_url,
            json.dumps(
                {
                    "board_id": str(self.board.id),
                    "provider": "shotdeck",
                    "title": "ShotDeck Frame",
                    "source_url": "https://shotdeck.com/browse/stills",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 422)
        self.assertTrue(resp.json()["blocked_remote"])

        # Metadata-only save succeeds cleanly without scraping
        resp_ok = self.client.post(
            clip_url,
            json.dumps(
                {
                    "board_id": str(self.board.id),
                    "provider": "shotdeck",
                    "title": "ShotDeck Reference",
                    "source_url": "https://shotdeck.com/browse/stills",
                    "allow_metadata_only": True,
                    "meta": {"lighting": "Low-Key", "framing": "Close-Up"},
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(resp_ok.status_code, 201)
        self.assertEqual(resp_ok.json()["item"]["kind"], BoardItem.Kind.SHOT_REF)

    @patch("apps.boards.services.shot_clipper.is_safe_url", return_value=True)
    @patch("apps.boards.services.shot_clipper.httpx.Client")
    def test_clip_public_html_page_extracts_og_image(self, mock_client_cls, _mock_safe):
        html_body = b'<html><head><meta property="og:title" content="Blade Runner 2049"><meta property="og:image" content="https://cdn.example.com/still.png"></head></html>'
        png_bytes = _make_sample_png_bytes()

        html_resp = httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, content=html_body)
        img_resp = httpx.Response(200, headers={"content-type": "image/png"}, content=png_bytes)

        ctx = mock_client_cls.return_value.__enter__.return_value
        ctx.stream.return_value.__enter__.side_effect = [html_resp, img_resp]

        clip_url = reverse("boards:shot_clip", kwargs={"workspace_id": self.ws.id})
        resp = self.client.post(
            clip_url,
            json.dumps({"board_id": str(self.board.id), "source_url": "https://film-grab.com/2019/05/24/blade/"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertEqual(data["item"]["title"], "Blade Runner 2049")
        self.assertNotIn("palette", data)
        self.assertEqual(MediaAsset.objects.filter(workspace=self.ws).count(), 1)
