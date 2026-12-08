from unittest.mock import patch

import httpx
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.boards.providers import get_provider, list_providers
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.organizations.models import Organization
from apps.workspaces.models import Workspace


class ShotProvidersTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Org")
        self.ws = Workspace.objects.create(organization=self.org, name="WS")
        self.user = User.objects.create_user(email="dp@example.com", password="pass", tos_accepted_at=timezone.now())
        OrgMembership.objects.create(user=self.user, organization=self.org, org_role=OrgMembership.OrgRole.OWNER)
        WorkspaceMembership.objects.create(
            user=self.user, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )
        self.client.force_login(self.user)

    def test_registry_and_curated_offline_search(self):
        slugs = [p["slug"] for p in list_providers()]
        self.assertEqual(slugs, ["curated", "filmgrab", "shotdeck", "unsplash"])

        url = reverse("boards:shot_search", kwargs={"workspace_id": self.ws.id})
        resp = self.client.get(url, {"provider": "curated", "q": "neon"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["provider"], "curated")
        self.assertGreaterEqual(len(data["results"]), 1)
        self.assertTrue(data["results"][0]["image_url"].startswith("data:image/svg+xml;base64,"))
        self.assertEqual(len(data["results"][0]["palette"]), 5)

        # Pinning a curated SVG result must preserve the full data URI without 500-char truncation
        import json

        from apps.boards.models import Board

        board = Board.objects.create(workspace=self.ws, created_by=self.user, title="Clip Check")
        first = data["results"][0]
        clip_resp = self.client.post(
            reverse("boards:shot_clip", kwargs={"workspace_id": self.ws.id}),
            json.dumps(
                {
                    "board_id": str(board.id),
                    "provider": "curated",
                    "title": first["title"],
                    "image_url": first["image_url"],
                    "palette": first["palette"],
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(clip_resp.status_code, 201)
        clipped = clip_resp.json()
        self.assertEqual(clipped["item"]["payload"]["image_url"], first["image_url"])
        self.assertEqual(clipped["inspiration"]["image_url"], first["image_url"])

    def test_shotdeck_provider_builds_deep_link_without_scraping(self):
        provider = get_provider("shotdeck")
        self.assertTrue(provider.requires_account)
        self.assertFalse(provider.supports_live_api)

        url = reverse("boards:shot_search", kwargs={"workspace_id": self.ws.id})
        resp = self.client.get(url, {"provider": "shotdeck", "q": "desk glow", "lighting": "Low-Key"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["requires_account"])
        self.assertIn("shotdeck.com/browse/stills", data["external_search_url"])
        self.assertIn("Low-Key", data["external_search_url"])
        self.assertIn("ShotDeck requires an active ShotDeck account", data["notice"])

    @patch("apps.boards.providers.filmgrab.httpx.get")
    def test_filmgrab_provider_parses_posts_and_handles_errors(self, mock_get):
        mock_posts = [
            {
                "id": 136782,
                "title": {"rendered": "Blade Runner 2049"},
                "link": "https://film-grab.com/2019/05/24/blade-runner-2049/",
                "content": {
                    "rendered": (
                        "<p>Director: Denis Villeneuve</p>"
                        "<p>Director of Photography: Roger Deakins</p>"
                        "<p>Year: 2017</p>"
                        '<img src="https://film-grab.com/wp-content/uploads/photo-gallery/thumb/br01.jpg?bwg=1">'
                    )
                },
            }
        ]
        mock_get.return_value = httpx.Response(200, json=mock_posts)

        url = reverse("boards:shot_search", kwargs={"workspace_id": self.ws.id})
        resp = self.client.get(url, {"provider": "filmgrab", "q": "blade"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data["results"]), 1)
        res = data["results"][0]
        self.assertEqual(res["film_source"], "Blade Runner 2049")
        self.assertIn("Roger Deakins", res["director_dp"])
        self.assertEqual(res["image_url"], "https://film-grab.com/wp-content/uploads/photo-gallery/br01.jpg")

        # Network error surfaces graceful error message without 500
        mock_get.side_effect = httpx.ConnectTimeout("timed out")
        err_resp = self.client.get(url, {"provider": "filmgrab", "q": "blade"})
        self.assertEqual(err_resp.status_code, 200)
        self.assertTrue(err_resp.json()["error"])

    @override_settings(UNSPLASH_ACCESS_KEY="")
    def test_unsplash_provider_reports_unconfigured_cleanly(self):
        url = reverse("boards:shot_search", kwargs={"workspace_id": self.ws.id})
        resp = self.client.get(url, {"provider": "unsplash", "q": "cinema"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertFalse(data["configured"])
        self.assertIn("UNSPLASH_ACCESS_KEY", data["notice"])
