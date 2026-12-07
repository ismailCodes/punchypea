import tempfile
from pathlib import Path

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.composer.column_gate import is_gated, missing, refusal
from apps.composer.models import Idea, IdeaGroup
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.organizations.models import Organization
from apps.workspaces.models import Workspace


class ColumnGateUnitTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Studio Org")
        self.ws = Workspace.objects.create(organization=self.org, name="Editorial")
        self.other_ws = Workspace.objects.create(organization=self.org, name="Other")

    def test_disabled_by_default(self):
        self.assertFalse(is_gated(self.ws.id))
        self.assertIsNone(refusal("", self.ws.id, "Ready to Record"))

    def test_workspace_and_column_filtering(self):
        with override_settings(
            IDEA_GATE_WORKSPACES=[str(self.ws.id)],
            IDEA_GATE_COLUMN="Ready to Record",
            IDEA_GATE_REQUIRED_SECTIONS=["Overview", "Script"],
        ):
            self.assertTrue(is_gated(self.ws.id))
            self.assertFalse(is_gated(self.other_ws.id))
            self.assertIsNone(refusal("", self.other_ws.id, "Ready to Record"))
            self.assertIsNone(refusal("", self.ws.id, "Backlog"))
            msg = refusal("", self.ws.id, "  ready to record  ")
            assert msg is not None
            self.assertIn("Overview: section missing", msg)
            self.assertIn("Script: section missing", msg)

    def test_wildcard_gates_all_workspaces(self):
        with override_settings(
            IDEA_GATE_WORKSPACES=["*"],
            IDEA_GATE_COLUMN="Production",
            IDEA_GATE_REQUIRED_SECTIONS=["Brief"],
        ):
            self.assertTrue(is_gated(self.ws.id))
            self.assertTrue(is_gated(self.other_ws.id))

    def test_aliases_placeholders_and_required_fields(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tpl = Path(tmpdir) / "card.md"
            tpl.write_text(
                "## Overview\n[describe hook]\n\n## Method\n- [ ] step 1\n- Duration: \n\n## Shots\n[shot list]\n",
                encoding="utf-8",
            )
            with override_settings(
                IDEA_GATE_WORKSPACES=[str(self.ws.id)],
                IDEA_GATE_COLUMN="Production",
                IDEA_GATE_TEMPLATE_PATH=str(tpl),
                IDEA_GATE_REQUIRED_SECTIONS=["Overview", "Method", "Shots"],
                IDEA_GATE_SECTION_ALIASES={"steps": "Method", "outline": "Method"},
                IDEA_GATE_NO_BLANK_SECTIONS=["Method"],
                IDEA_GATE_REQUIRED_FIELDS={"Duration": r"duration|length"},
            ):
                # Template placeholder text counts as still empty
                problems = missing("## Overview\n[describe hook]\n\n## Steps\n- [ ? ] draft step\n\n## Shots\nA-roll")
                self.assertIn("Overview: still empty", problems)
                self.assertIn("Method: unresolved placeholders in - [ ? ] draft step", problems)
                self.assertIn("Duration: missing value", problems)
                self.assertNotIn("Shots: section missing", problems)

                # Fully filled via alias passes cleanly
                valid = (
                    "## Overview\nStrong 3-second hook.\n\n"
                    "## Steps\n- Intro shot\n- Demo walkthrough\nDuration: 45s\n\n"
                    "## Shots\nWide studio angle + screen recording\n"
                )
                self.assertEqual(missing(valid), [])
                self.assertIsNone(refusal(valid, self.ws.id, "Production"))


class ColumnGateViewIntegrationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="editor@example.com",
            password="testpass123",
            tos_accepted_at=timezone.now(),
        )
        self.org = Organization.objects.create(name="Org")
        self.ws = Workspace.objects.create(organization=self.org, name="Channel")
        OrgMembership.objects.create(user=self.user, organization=self.org, org_role=OrgMembership.OrgRole.OWNER)
        WorkspaceMembership.objects.create(
            user=self.user, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )
        self.backlog = IdeaGroup.objects.create(workspace=self.ws, name="Backlog", position=0)
        self.ready = IdeaGroup.objects.create(workspace=self.ws, name="Ready", position=1)
        self.client.force_login(self.user)

    def test_create_edit_and_move_respect_gate(self):
        gate_settings = dict(
            IDEA_GATE_WORKSPACES=[str(self.ws.id)],
            IDEA_GATE_COLUMN="Ready",
            IDEA_GATE_REQUIRED_SECTIONS=["Brief"],
        )
        with override_settings(**gate_settings):
            # Creating directly in gated column without Brief returns 409
            r = self.client.post(
                reverse("composer:idea_create", kwargs={"workspace_id": self.ws.id}),
                {"title": "Video A", "description": "No brief yet", "group": str(self.ready.id)},
            )
            self.assertEqual(r.status_code, 409)
            self.assertIn("Brief: section missing", r.content.decode())
            self.assertEqual(Idea.objects.count(), 0)

            # Creating in Backlog succeeds
            r = self.client.post(
                reverse("composer:idea_create", kwargs={"workspace_id": self.ws.id}),
                {"title": "Video A", "description": "Draft notes", "group": str(self.backlog.id)},
            )
            self.assertEqual(r.status_code, 204)
            idea = Idea.objects.get(title="Video A")

            # Moving to Ready without Brief returns 409 and keeps group unchanged
            r = self.client.post(
                reverse("composer:idea_move", kwargs={"workspace_id": self.ws.id, "idea_id": idea.id}),
                {"group": str(self.ready.id), "position": "0"},
            )
            self.assertEqual(r.status_code, 409)
            idea.refresh_from_db()
            self.assertEqual(idea.group_id, self.backlog.id)

            # Editing description and moving to Ready in one submit succeeds
            r = self.client.post(
                reverse("composer:idea_edit", kwargs={"workspace_id": self.ws.id, "idea_id": idea.id}),
                {"title": "Video A", "description": "## Brief\nShoot outdoors.", "group": str(self.ready.id)},
            )
            self.assertEqual(r.status_code, 204)
            idea.refresh_from_db()
            self.assertEqual(idea.group_id, self.ready.id)
