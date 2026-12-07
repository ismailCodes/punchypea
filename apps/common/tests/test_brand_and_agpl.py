from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.client_portal.models import MagicLinkToken
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.organizations.models import Organization
from apps.workspaces.models import Workspace


class BrandAndAgplComplianceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="brand@example.com",
            password="testpass123",
            tos_accepted_at=timezone.now(),
        )
        self.org = Organization.objects.create(name="Org")
        self.ws = Workspace.objects.create(organization=self.org, name="Workspace")
        OrgMembership.objects.create(user=self.user, organization=self.org, org_role=OrgMembership.OrgRole.OWNER)
        WorkspaceMembership.objects.create(
            user=self.user, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )

    def test_login_and_authenticated_shell_render_brand_and_agpl_source_link(self):
        login_resp = self.client.get(reverse("account_login"))
        self.assertEqual(login_resp.status_code, 200)
        self.assertContains(login_resp, settings.BRAND_NAME)
        self.assertContains(login_resp, settings.BRAND_SOURCE_URL)
        self.assertContains(login_resp, "Source")

        self.client.force_login(self.user)
        cal_resp = self.client.get(reverse("calendar:calendar", kwargs={"workspace_id": self.ws.id}))
        self.assertEqual(cal_resp.status_code, 200)
        self.assertContains(cal_resp, settings.BRAND_NAME)
        self.assertContains(cal_resp, settings.BRAND_SOURCE_URL)
        self.assertContains(cal_resp, "GNU AGPL-3.0")

    def test_override_brand_settings_propagates_to_ui(self):
        with override_settings(BRAND_NAME="AcmePulse", BRAND_SOURCE_URL="https://example.org/acmepulse"):
            resp = self.client.get(reverse("account_login"))
            self.assertContains(resp, "AcmePulse")
            self.assertContains(resp, "https://example.org/acmepulse")

    def test_client_portal_renders_agpl_source_footer(self):
        client_user = User.objects.create_user(
            email="client@example.com",
            password="testpass123",
            tos_accepted_at=timezone.now(),
        )
        WorkspaceMembership.objects.create(
            user=client_user,
            workspace=self.ws,
            workspace_role=WorkspaceMembership.WorkspaceRole.CLIENT,
        )
        token = MagicLinkToken.objects.create(user=client_user, workspace=self.ws)
        self.client.post(reverse("client_portal:magic_link_entry", kwargs={"token": token.token}))

        resp = self.client.get(reverse("client_portal:approval_queue"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, settings.BRAND_SOURCE_URL)
        self.assertContains(resp, "Source")

    def test_default_brand_configuration_is_punchypea(self):
        self.assertEqual(settings.BRAND_NAME, "PunchyPea")
        self.assertEqual(settings.BRAND_SLUG, "punchypea")
        self.assertEqual(settings.BRAND_SOURCE_URL, "https://github.com/ismailCodes/punchypea")
        self.assertEqual(settings.BRAND_LICENSE_NAME, "GNU AGPL-3.0")
