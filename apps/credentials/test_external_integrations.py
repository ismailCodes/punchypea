"""Tests for org-level ExternalIntegration, credential resolution, gates, and UI."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from django.db import connection
from django.http import HttpResponse
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.boards.providers import list_providers, search_provider
from apps.credentials.gates import get_feature_gate, require_feature_gate
from apps.credentials.integrations_registry import (
    derive_integration_is_configured,
    resolve_integration_credentials,
    resolve_integration_status,
)
from apps.credentials.models import ExternalIntegration
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.organizations.models import Organization
from apps.workspaces.models import Workspace


def _mock_response(status_code=200, json_data=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json = MagicMock(return_value=json_data or {})
    return resp


class ExternalIntegrationModelAndResolutionTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Studio Org")
        self.workspace = Workspace.objects.create(organization=self.org, name="Main Workspace")

    def test_encryption_at_rest_and_masking(self):
        row = ExternalIntegration.objects.create(
            organization=self.org,
            provider=ExternalIntegration.Provider.LLM,
            credentials={
                "provider": "openai",
                "api_key": "sk-super-secret-value-9876",
                "model": "gpt-4o-mini",
            },
        )
        self.assertTrue(row.is_configured)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT credentials FROM credentials_external_integration WHERE id = %s",
                [str(row.id)],
            )
            raw_db_value = cursor.fetchone()[0]
        self.assertNotIn("sk-super-secret-value-9876", raw_db_value)

        row.refresh_from_db()
        self.assertEqual(row.credentials["api_key"], "sk-super-secret-value-9876")
        masked = row.masked_credentials
        self.assertEqual(masked["provider"], "openai")
        self.assertEqual(masked["model"], "gpt-4o-mini")
        self.assertEqual(masked["api_key"], "****9876")

    def test_derive_is_configured_checks_required_fields_and_choices(self):
        self.assertTrue(derive_integration_is_configured("youtube_data", {"api_key": "AIza-123"}))
        self.assertFalse(derive_integration_is_configured("youtube_data", {"api_key": "   "}))
        self.assertFalse(derive_integration_is_configured("llm", {"provider": "invalid", "api_key": "sk-123"}))
        self.assertTrue(derive_integration_is_configured("llm", {"provider": "anthropic", "api_key": "sk-ant-123"}))

    def test_env_override_takes_precedence_over_ui_row(self):
        ExternalIntegration.objects.create(
            organization=self.org,
            provider="youtube_data",
            credentials={"api_key": "ui-yt-key"},
        )
        with override_settings(YOUTUBE_DATA_API_KEY=""):
            status = resolve_integration_status(self.org, "youtube_data")
            self.assertTrue(status["configured"])
            self.assertEqual(status["source"], "ui")
            self.assertEqual(resolve_integration_credentials(self.org, "youtube_data"), {"api_key": "ui-yt-key"})

        with override_settings(YOUTUBE_DATA_API_KEY="env-yt-key"):
            status = resolve_integration_status(self.org, "youtube_data")
            self.assertTrue(status["configured"])
            self.assertEqual(status["source"], "env")
            self.assertEqual(resolve_integration_credentials(self.org, "youtube_data"), {"api_key": "env-yt-key"})

        with (
            patch.dict("os.environ", {"YOUTUBE_DATA_API_KEY": "shell-leak-key"}),
            override_settings(YOUTUBE_DATA_API_KEY=""),
        ):
            status = resolve_integration_status(self.org, "youtube_data")
            self.assertTrue(status["configured"])
            self.assertEqual(status["source"], "ui")
            self.assertEqual(resolve_integration_credentials(self.org, "youtube_data"), {"api_key": "ui-yt-key"})

    @override_settings(UNSPLASH_ACCESS_KEY="")
    @patch("apps.boards.providers.unsplash.httpx.get")
    def test_unsplash_provider_resolves_org_integration(self, mock_get):
        providers_before = {p["slug"]: p for p in list_providers(organization=self.org)}
        self.assertFalse(providers_before["unsplash"]["configured"])

        ExternalIntegration.objects.create(
            organization=self.org,
            provider="unsplash",
            credentials={"access_key": "org-unsplash-key"},
        )
        providers_after = {p["slug"]: p for p in list_providers(organization=self.org)}
        self.assertTrue(providers_after["unsplash"]["configured"])

        mock_get.return_value = _mock_response(200, {"results": []})
        resp = search_provider("unsplash", "neon studio", organization=self.org)
        self.assertTrue(resp.configured)
        self.assertEqual(mock_get.call_args.kwargs["headers"]["Authorization"], "Client-ID org-unsplash-key")

    @override_settings(UNSPLASH_ACCESS_KEY="")
    @patch("apps.composer.views.httpx.get")
    def test_composer_unsplash_search_uses_org_integration(self, mock_get):
        user = User.objects.create_user(email="u_uns@test.com", password="pw", tos_accepted_at=timezone.now())
        OrgMembership.objects.filter(user=user).delete()
        OrgMembership.objects.create(user=user, organization=self.org, org_role=OrgMembership.OrgRole.OWNER)
        WorkspaceMembership.objects.create(
            user=user, workspace=self.workspace, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )
        ExternalIntegration.objects.create(
            organization=self.org, provider="unsplash", credentials={"access_key": "comp-unsplash-key"}
        )
        self.client.force_login(user)
        mock_get.return_value = _mock_response(200, {"results": [], "total": 0})
        url = reverse("composer:unsplash_search", kwargs={"workspace_id": self.workspace.id})
        resp = self.client.get(url, {"q": "coffee"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(mock_get.call_args.kwargs["headers"]["Authorization"], "Client-ID comp-unsplash-key")


class FeatureGateAndDecoratorTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Gate Org")
        self.ws = Workspace.objects.create(organization=self.org, name="Gate WS")
        self.admin = User.objects.create_user(email="admin@example.com", password="pw", tos_accepted_at=timezone.now())
        self.member = User.objects.create_user(
            email="member@example.com", password="pw", tos_accepted_at=timezone.now()
        )
        OrgMembership.objects.create(user=self.admin, organization=self.org, org_role=OrgMembership.OrgRole.ADMIN)
        OrgMembership.objects.create(user=self.member, organization=self.org, org_role=OrgMembership.OrgRole.MEMBER)
        WorkspaceMembership.objects.create(
            user=self.admin, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )
        WorkspaceMembership.objects.create(
            user=self.member, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.EDITOR
        )

    @override_settings(YOUTUBE_DATA_API_KEY="", TIKTOK_RESEARCH_API_KEY="")
    def test_gate_differentiates_admin_vs_non_admin(self):
        admin_gate = get_feature_gate(
            self.org, "idea_reference_lookup", user=self.admin, return_url="/workspace/1/ideas/2/"
        )
        self.assertFalse(admin_gate["allowed"])
        self.assertTrue(admin_gate["is_org_admin"])
        self.assertIn("highlight=youtube_data", admin_gate["settings_url"])
        self.assertIn("next=", admin_gate["settings_url"])

        member_gate = get_feature_gate(self.org, "idea_reference_lookup", user=self.member)
        self.assertFalse(member_gate["allowed"])
        self.assertFalse(member_gate["is_org_admin"])
        self.assertIn("Ask an organization admin", member_gate["non_admin_message"])

    @override_settings(YOUTUBE_DATA_API_KEY="", TIKTOK_RESEARCH_API_KEY="")
    def test_require_feature_gate_returns_412_with_partial(self):
        @require_feature_gate("idea_reference_lookup")
        def dummy_view(request, workspace_id):
            return HttpResponse("OK")

        rf = self.client.request() if False else None
        del rf
        from django.test import RequestFactory

        req = RequestFactory().post(f"/workspace/{self.ws.id}/ideas/find/")
        req.user = self.admin
        req.org = self.org
        resp = dummy_view(req, workspace_id=self.ws.id)
        self.assertEqual(resp.status_code, 412)
        self.assertIn("Competitor Reference Lookup requires an integration key", resp.content.decode())

        ExternalIntegration.objects.create(
            organization=self.org,
            provider="youtube_data",
            credentials={"api_key": "yt-key"},
        )
        allowed_resp = dummy_view(req, workspace_id=self.ws.id)
        self.assertEqual(allowed_resp.status_code, 200)
        self.assertEqual(allowed_resp.content, b"OK")


class IntegrationsSettingsViewTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="UI Org")
        self.ws = Workspace.objects.create(organization=self.org, name="UI WS")
        self.admin = User.objects.create_user(email="owner@example.com", password="pw", tos_accepted_at=timezone.now())
        self.member = User.objects.create_user(
            email="viewer@example.com", password="pw", tos_accepted_at=timezone.now()
        )
        OrgMembership.objects.filter(user__in=[self.admin, self.member]).delete()
        OrgMembership.objects.create(user=self.admin, organization=self.org, org_role=OrgMembership.OrgRole.OWNER)
        OrgMembership.objects.create(user=self.member, organization=self.org, org_role=OrgMembership.OrgRole.MEMBER)
        WorkspaceMembership.objects.create(
            user=self.admin, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )

    def test_non_admin_forbidden_and_admin_can_list_highlight_and_back(self):
        url = reverse("credentials:integrations_list")
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(url).status_code, 403)

        self.client.force_login(self.admin)
        resp = self.client.get(url, {"highlight": "youtube_data", "next": f"/workspace/{self.ws.id}/create/"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Needed for feature")
        self.assertContains(resp, f"/workspace/{self.ws.id}/create/")

        # Reject external open-redirect next URLs
        resp_unsafe = self.client.get(url, {"next": "https://evil.example/steal"})
        self.assertEqual(resp_unsafe.status_code, 200)
        self.assertNotContains(resp_unsafe, "https://evil.example/steal")

    @patch("apps.credentials.services.httpx.get")
    def test_save_test_and_remove_integration_via_htmx(self, mock_get):
        self.client.force_login(self.admin)
        save_url = reverse("credentials:integration_save", kwargs={"provider": "llm"})
        resp = self.client.post(
            save_url,
            {
                "field_provider": "openai",
                "field_api_key": "sk-test-123456",
                "field_model": "gpt-4o-mini",
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Configured via UI")
        self.assertContains(resp, "****3456")

        # Updating model without re-entering secret preserves existing api_key
        resp_upd = self.client.post(
            save_url,
            {
                "field_provider": "openai",
                "field_api_key": "",
                "field_model": "gpt-4o",
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(resp_upd.status_code, 200)
        row = ExternalIntegration.objects.get(organization=self.org, provider="llm")
        self.assertEqual(row.credentials["api_key"], "sk-test-123456")
        self.assertEqual(row.credentials["model"], "gpt-4o")

        # Test connection
        mock_get.return_value = _mock_response(200, {"data": []})
        test_url = reverse("credentials:integration_test", kwargs={"provider": "llm"})
        test_resp = self.client.post(test_url, {}, HTTP_HX_REQUEST="true")
        self.assertEqual(test_resp.status_code, 200)
        self.assertContains(test_resp, "Connection OK:")
        row.refresh_from_db()
        self.assertTrue(row.test_ok)
        self.assertIsNotNone(row.tested_at)

        # Remove
        rm_url = reverse("credentials:integration_remove", kwargs={"provider": "llm"})
        rm_resp = self.client.post(rm_url, {}, HTTP_HX_REQUEST="true")
        self.assertEqual(rm_resp.status_code, 200)
        self.assertContains(rm_resp, "Not configured")
        self.assertFalse(ExternalIntegration.objects.filter(organization=self.org, provider="llm").exists())

    def test_gsc_connection_validation(self):
        self.client.force_login(self.admin)
        ExternalIntegration.objects.create(
            organization=self.org,
            provider="google_search_console",
            credentials={
                "site_url": "https://example.com",
                "credentials_json": json.dumps(
                    {
                        "type": "service_account",
                        "client_email": "bot@example.iam.gserviceaccount.com",
                        "private_key": "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n",
                    }
                ),
            },
        )
        test_url = reverse("credentials:integration_test", kwargs={"provider": "google_search_console"})
        resp = self.client.post(test_url, {}, HTTP_HX_REQUEST="true")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Valid service account JSON for https://example.com")
