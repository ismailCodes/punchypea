import io
import json
from unittest.mock import patch

import httpx
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.accounts.models import User
from apps.boards.models import Board, BoardItem, ShotInspiration
from apps.boards.services.palette import extract_color_palette, name_hex_color
from apps.media_library.models import MediaAsset
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.organizations.models import Organization
from apps.workspaces.models import Workspace


def _make_multicolor_png_bytes() -> bytes:
    img = Image.new("RGB", (100, 100))
    pixels = img.load()
    assert pixels is not None
    bands = [
        (15, 23, 42),
        (79, 70, 229),
        (245, 158, 11),
        (16, 185, 129),
        (225, 29, 72),
    ]
    for y in range(100):
        color = bands[min(4, y // 20)]
        for x in range(100):
            pixels[x, y] = color
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_solid_png_bytes(rgb=(33, 52, 72)) -> bytes:
    img = Image.new("RGB", (40, 40), rgb)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class PaletteAndClipperTests(TestCase):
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

    def test_extract_color_palette_returns_five_distinct_colors(self):
        palette = extract_color_palette(_make_multicolor_png_bytes(), num_colors=5)
        self.assertEqual(len(palette), 5)
        hexes = {c["hex"] for c in palette}
        self.assertEqual(len(hexes), 5)
        for entry in palette:
            self.assertRegex(entry["hex"], r"^#[0-9A-F]{6}$")
            self.assertTrue(entry["name"])

    def test_extract_color_palette_handles_solid_and_corrupt_inputs(self):
        solid_palette = extract_color_palette(_make_solid_png_bytes(), num_colors=5)
        self.assertEqual(len(solid_palette), 1)
        self.assertEqual(name_hex_color("#213448"), "Oxford Blue")
        self.assertEqual(extract_color_palette(b""), [])
        self.assertEqual(extract_color_palette(b"not-an-image"), [])

    def test_clip_uploaded_frame_creates_asset_inspiration_and_shot_card(self):
        png_bytes = _make_multicolor_png_bytes()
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
        self.assertEqual(len(data["palette"]), 5)
        self.assertEqual(MediaAsset.objects.filter(workspace=self.ws).count(), 1)
        self.assertEqual(ShotInspiration.objects.filter(workspace=self.ws).count(), 1)
        item = BoardItem.objects.get(id=data["item"]["id"])
        self.assertEqual(item.kind, BoardItem.Kind.SHOT_REF)
        self.assertEqual(len(item.payload_json["palette"]), 5)
        self.assertEqual(item.payload_json["meta"]["framing"], "Medium Close-Up")

    def test_extract_palette_endpoint_spawns_swatch_card(self):
        png_bytes = _make_multicolor_png_bytes()
        uploaded = SimpleUploadedFile("still.png", png_bytes, content_type="image/png")
        from apps.media_library.services import create_asset

        asset = create_asset(self.org, self.ws, uploaded, self.user, title="Still")
        item = BoardItem.objects.create(
            board=self.board,
            kind=BoardItem.Kind.IMAGE,
            media_asset=asset,
            title="Still",
            x=100,
            y=100,
        )
        url = reverse(
            "boards:item_extract_palette",
            kwargs={"workspace_id": self.ws.id, "board_id": self.board.id, "item_id": item.id},
        )
        resp = self.client.post(url, json.dumps({"spawn_swatch": True}), content_type="application/json")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data["palette"]), 5)
        self.assertEqual(data["swatch_item"]["kind"], BoardItem.Kind.SWATCH)
        self.assertEqual(len(data["swatch_item"]["payload"]["colors"]), 5)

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
    def test_clip_public_html_page_extracts_og_image_and_palette(self, mock_client_cls, _mock_safe):
        html_body = b'<html><head><meta property="og:title" content="Blade Runner 2049"><meta property="og:image" content="https://cdn.example.com/still.png"></head></html>'
        png_bytes = _make_multicolor_png_bytes()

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
        self.assertEqual(len(data["palette"]), 5)
