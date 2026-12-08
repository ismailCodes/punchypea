import json

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.boards.models import Board, BoardEdge, BoardItem
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.organizations.models import Organization
from apps.workspaces.models import Workspace


class BoardModelsAndPermissionsTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Studio Org")
        self.ws = Workspace.objects.create(organization=self.org, name="Main Workspace")
        self.other_ws = Workspace.objects.create(organization=self.org, name="Other Workspace")

        self.owner = User.objects.create_user(
            email="owner@example.com", password="pass", tos_accepted_at=timezone.now()
        )
        self.client_user = User.objects.create_user(
            email="client@example.com", password="pass", tos_accepted_at=timezone.now()
        )
        self.viewer_user = User.objects.create_user(
            email="viewer@example.com", password="pass", tos_accepted_at=timezone.now()
        )

        for u, org_role in (
            (self.owner, OrgMembership.OrgRole.OWNER),
            (self.client_user, OrgMembership.OrgRole.MEMBER),
            (self.viewer_user, OrgMembership.OrgRole.MEMBER),
        ):
            OrgMembership.objects.create(user=u, organization=self.org, org_role=org_role)

        WorkspaceMembership.objects.create(
            user=self.owner, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )
        WorkspaceMembership.objects.create(
            user=self.client_user, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.CLIENT
        )
        WorkspaceMembership.objects.create(
            user=self.viewer_user, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.VIEWER
        )

        self.board = Board.objects.create(
            workspace=self.ws,
            created_by=self.owner,
            title="Launch Film Board",
            template_key="blank",
        )
        self.note = BoardItem.objects.create(
            board=self.board,
            kind=BoardItem.Kind.NOTE,
            title="Hook",
            x=100,
            y=100,
            payload_json={"body": "Opening hook"},
        )

    def test_model_validation_guards(self):
        # Self-parent board rejected
        self.board.parent_board = self.board
        with self.assertRaises(ValidationError):
            self.board.clean()
        self.board.parent_board = None

        # Cross-workspace parent board rejected
        foreign_board = Board.objects.create(workspace=self.other_ws, title="Foreign")
        self.board.parent_board = foreign_board
        with self.assertRaises(ValidationError):
            self.board.clean()
        self.board.parent_board = None

        # Cycle guard across two boards
        child = Board.objects.create(workspace=self.ws, parent_board=self.board, title="Child")
        self.board.parent_board = child
        with self.assertRaises(ValidationError):
            self.board.clean()
        self.board.parent_board = None

        # Self-edge rejected
        edge = BoardEdge(board=self.board, from_item=self.note, to_item=self.note)
        with self.assertRaises(ValidationError):
            edge.clean()

    def test_cross_workspace_isolation(self):
        self.client.force_login(self.owner)
        # Owner is not a member of other_ws
        url = reverse("boards:board_list", kwargs={"workspace_id": self.other_ws.id})
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_client_and_viewer_are_strictly_readonly(self):
        for role_user in (self.client_user, self.viewer_user):
            self.client.force_login(role_user)

            # Reads allowed
            self.assertEqual(
                self.client.get(reverse("boards:board_list", kwargs={"workspace_id": self.ws.id})).status_code, 200
            )
            detail_resp = self.client.get(
                reverse("boards:board_detail", kwargs={"workspace_id": self.ws.id, "board_id": self.board.id})
            )
            self.assertEqual(detail_resp.status_code, 200)
            self.assertContains(detail_resp, "Read only")
            self.assertEqual(
                self.client.get(
                    reverse("boards:board_state", kwargs={"workspace_id": self.ws.id, "board_id": self.board.id})
                ).status_code,
                200,
            )

            # Writes denied
            self.assertEqual(
                self.client.post(
                    reverse("boards:board_create", kwargs={"workspace_id": self.ws.id}),
                    {"title": "Illegal", "template_key": "blank"},
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(
                    reverse("boards:board_update", kwargs={"workspace_id": self.ws.id, "board_id": self.board.id}),
                    json.dumps({"title": "Hacked"}),
                    content_type="application/json",
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(
                    reverse("boards:item_create", kwargs={"workspace_id": self.ws.id, "board_id": self.board.id}),
                    json.dumps({"kind": "note", "title": "Nope"}),
                    content_type="application/json",
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.patch(
                    reverse(
                        "boards:item_update",
                        kwargs={"workspace_id": self.ws.id, "board_id": self.board.id, "item_id": self.note.id},
                    ),
                    json.dumps({"x": 500}),
                    content_type="application/json",
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(
                    reverse("boards:promote_to_post", kwargs={"workspace_id": self.ws.id, "board_id": self.board.id})
                ).status_code,
                403,
            )

    def test_column_stacking_unsorted_subboard_and_edges_crud(self):
        self.client.force_login(self.owner)
        items_url = reverse("boards:item_create", kwargs={"workspace_id": self.ws.id, "board_id": self.board.id})

        # Create column
        col_resp = self.client.post(
            items_url,
            json.dumps({"kind": "column", "title": "Story", "x": 40, "y": 40}),
            content_type="application/json",
        )
        self.assertEqual(col_resp.status_code, 201)
        col_id = col_resp.json()["item"]["id"]

        # Create two cards inside column -> verify auto-incremented position
        c1_resp = self.client.post(
            items_url,
            json.dumps({"kind": "note", "title": "Beat 1", "parent_column_id": col_id}),
            content_type="application/json",
        )
        c2_resp = self.client.post(
            items_url,
            json.dumps({"kind": "checklist", "title": "Checks", "parent_column_id": col_id}),
            content_type="application/json",
        )
        self.assertEqual(c1_resp.json()["item"]["position"], 0)
        self.assertEqual(c2_resp.json()["item"]["position"], 1)
        c1_id = c1_resp.json()["item"]["id"]
        c2_id = c2_resp.json()["item"]["id"]

        # Reorder c2 to position 0 inside column
        upd_c2 = self.client.patch(
            reverse(
                "boards:item_update",
                kwargs={"workspace_id": self.ws.id, "board_id": self.board.id, "item_id": c2_id},
            ),
            json.dumps({"parent_column_id": col_id, "position": 0}),
            content_type="application/json",
        )
        self.assertEqual(upd_c2.status_code, 200)
        self.assertEqual(BoardItem.objects.get(id=c2_id).position, 0)
        self.assertEqual(BoardItem.objects.get(id=c1_id).position, 1)

        # Move c1 to Unsorted tray -> detaches from column
        unsort = self.client.patch(
            reverse(
                "boards:item_update",
                kwargs={"workspace_id": self.ws.id, "board_id": self.board.id, "item_id": c1_id},
            ),
            json.dumps({"is_unsorted": True}),
            content_type="application/json",
        )
        self.assertEqual(unsort.status_code, 200)
        self.assertTrue(unsort.json()["item"]["is_unsorted"])
        self.assertIsNone(unsort.json()["item"]["parent_column_id"])

        # Create sub-board item -> automatically creates nested Board with breadcrumb back to parent
        sub_resp = self.client.post(
            items_url,
            json.dumps({"kind": "subboard", "title": "Lighting Moodboard"}),
            content_type="application/json",
        )
        self.assertEqual(sub_resp.status_code, 201)
        sub_item = sub_resp.json()["item"]
        self.assertIsNotNone(sub_item["target_board_id"])
        sub_board = Board.objects.get(id=sub_item["target_board_id"])
        self.assertEqual(sub_board.parent_board_id, self.board.id)

        state_resp = self.client.get(
            reverse("boards:board_state", kwargs={"workspace_id": self.ws.id, "board_id": sub_board.id})
        )
        crumbs = [c["title"] for c in state_resp.json()["breadcrumbs"]]
        self.assertEqual(crumbs, ["Launch Film Board", "Lighting Moodboard"])

        # Create and delete edge
        edge_resp = self.client.post(
            reverse("boards:edge_create", kwargs={"workspace_id": self.ws.id, "board_id": self.board.id}),
            json.dumps({"from_item_id": str(self.note.id), "to_item_id": col_id, "label": "Next"}),
            content_type="application/json",
        )
        self.assertEqual(edge_resp.status_code, 201)
        edge_id = edge_resp.json()["edge"]["id"]
        del_edge = self.client.delete(
            reverse(
                "boards:edge_delete",
                kwargs={"workspace_id": self.ws.id, "board_id": self.board.id, "edge_id": edge_id},
            )
        )
        self.assertEqual(del_edge.status_code, 200)
        self.assertEqual(BoardEdge.objects.filter(id=edge_id).count(), 0)
