from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.composer.models import Idea, IdeaGroup
from apps.composer.views import _render_idea_body
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.organizations.models import Organization
from apps.workspaces.models import Workspace


class IdeaPageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="creator@example.com",
            password="testpass123",
            tos_accepted_at=timezone.now(),
        )
        self.org = Organization.objects.create(name="Org")
        self.ws = Workspace.objects.create(organization=self.org, name="Main")
        self.other_ws = Workspace.objects.create(organization=self.org, name="Other")
        OrgMembership.objects.create(user=self.user, organization=self.org, org_role=OrgMembership.OrgRole.OWNER)
        WorkspaceMembership.objects.create(
            user=self.user, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )
        self.group = IdeaGroup.objects.create(workspace=self.ws, name="Backlog", position=0)
        self.idea = Idea.objects.create(
            workspace=self.ws,
            author=self.user,
            group=self.group,
            title="Launch walkthrough",
            description="## Overview\nExplain setup.\n- Step one\n- See https://example.com/?a=1&b=2\n",
            tags=["launch"],
        )
        self.client.force_login(self.user)

    def test_render_idea_body_formats_markdown_and_escapes_html(self):
        html = str(_render_idea_body("## Plan\n- First <script>alert(1)</script>\nhttps://example.com"))
        self.assertIn("<h2>Plan</h2>", html)
        self.assertIn("<ul><li>First &lt;script&gt;alert(1)&lt;/script&gt;</li></ul>", html)
        self.assertNotIn("<script>", html)
        self.assertIn('<a href="https://example.com"', html)

    def test_idea_page_renders_and_enforces_workspace_scope(self):
        url = reverse("composer:idea_page", kwargs={"workspace_id": self.ws.id, "idea_id": self.idea.id})
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Launch walkthrough")
        self.assertContains(resp, "<h2>Overview</h2>")
        self.assertContains(resp, "Backlog")

        foreign_url = reverse("composer:idea_page", kwargs={"workspace_id": self.other_ws.id, "idea_id": self.idea.id})
        self.assertEqual(self.client.get(foreign_url).status_code, 403)

    def test_board_renders_open_link_only_when_description_present(self):
        empty = Idea.objects.create(workspace=self.ws, author=self.user, group=self.group, title="Empty card")
        board_url = reverse("composer:create_landing", kwargs={"workspace_id": self.ws.id})
        resp = self.client.get(board_url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(
            resp, reverse("composer:idea_page", kwargs={"workspace_id": self.ws.id, "idea_id": self.idea.id})
        )
        self.assertNotContains(
            resp, reverse("composer:idea_page", kwargs={"workspace_id": self.ws.id, "idea_id": empty.id})
        )
