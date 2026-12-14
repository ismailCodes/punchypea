from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.boards.models import Board
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.organizations.models import Organization
from apps.workspaces.models import Workspace


class CanvasMobileLayoutTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Studio Org")
        self.ws = Workspace.objects.create(organization=self.org, name="Creative Studio")
        self.owner = User.objects.create_user(
            email="owner@example.com", password="pass", tos_accepted_at=timezone.now()
        )
        OrgMembership.objects.create(user=self.owner, organization=self.org, org_role=OrgMembership.OrgRole.OWNER)
        WorkspaceMembership.objects.create(
            user=self.owner, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )
        self.viewer = User.objects.create_user(
            email="viewer@example.com", password="pass", tos_accepted_at=timezone.now()
        )
        WorkspaceMembership.objects.create(
            user=self.viewer, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.VIEWER
        )
        self.board = Board.objects.create(workspace=self.ws, title="Launch Campaign Canvas", created_by=self.owner)

    def test_board_detail_renders_full_bleed_canvas_and_thumb_dock(self):
        self.client.force_login(self.owner)
        url = reverse("boards:board_detail", kwargs={"workspace_id": self.ws.id, "board_id": self.board.id})
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "pp-canvas-fullscreen")
        self.assertContains(resp, 'data-test="toggle-app-sidebar"')
        self.assertContains(resp, 'data-test="toggle-tool-rail"')
        self.assertContains(resp, "pp-zoom-pill")
        self.assertContains(resp, 'data-test="pan-mode-toggle"')
        self.assertContains(resp, "fitToScreen()")
        self.assertContains(resp, 'data-test="mobile-dock-tools-btn"')
        self.assertNotContains(resp, "onboarding-checklist")

    def test_viewer_gets_sidebar_toggle_and_zoom_dock_without_edit_controls(self):
        self.client.force_login(self.viewer)
        url = reverse("boards:board_detail", kwargs={"workspace_id": self.ws.id, "board_id": self.board.id})
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Read only")
        self.assertContains(resp, 'data-test="toggle-app-sidebar"')
        self.assertContains(resp, 'data-test="pan-mode-toggle"')
        self.assertContains(resp, "fitToScreen()")

    def test_non_canvas_board_list_retains_standard_layout(self):
        self.client.force_login(self.owner)
        url = reverse("boards:board_list", kwargs={"workspace_id": self.ws.id})
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "pp-canvas-fullscreen")
        self.assertContains(resp, 'title="Toggle menu"')
