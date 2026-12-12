"""Comprehensive verification for Multi-Workspace MCP, 58 Tools, Resources, Prompts, and REST Scoping."""

from __future__ import annotations

import io
import json
from datetime import time, timedelta
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone
from PIL import Image

from apps.api_keys import services as key_services
from apps.api_keys.models import ApiKey
from apps.boards.models import Board
from apps.calendar.models import PostingSlot, Queue
from apps.composer.models import IdeaGroup, PlatformPost, Post
from apps.intelligence.models import IntelligenceSubscription, IntelligenceUsageEvent
from apps.media_library.models import MediaAsset
from apps.members.models import PERMISSION_KEYS, WorkspaceMembership
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace

MCP_URL = "/api/v1/mcp/"


def _make_png_bytes() -> bytes:
    img = Image.new("RGB", (60, 60))
    pixels = img.load()
    assert pixels is not None
    bands = [(15, 23, 42), (79, 70, 229), (245, 158, 11), (16, 185, 129), (225, 29, 72)]
    for y in range(60):
        color = bands[min(4, y // 12)]
        for x in range(60):
            pixels[x, y] = color
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


TINY_PNG = _make_png_bytes()


class _SecureClient(Client):
    def generic(self, method, path, *args, **kwargs):
        kwargs["secure"] = True
        return super().generic(method, path, *args, **kwargs)


def _rpc(method: str, params: dict | None = None, *, req_id: int = 1) -> dict:
    msg: dict = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        msg["params"] = params
    return msg


def _mcp(client: Client, method: str, params: dict | None = None):
    r = client.post(MCP_URL, data=json.dumps(_rpc(method, params)), content_type="application/json")
    return r.status_code, r.json()


def _call_tool(client: Client, name: str, arguments: dict | None = None):
    status, body = _mcp(client, "tools/call", {"name": name, "arguments": arguments or {}})
    assert status == 200, body
    if "error" in body:
        return False, body["error"]
    return True, json.loads(body["result"]["content"][0]["text"])


@pytest.fixture
def env_setup(db):
    from apps.accounts.models import User

    user = User.objects.create_user(
        email="multi@example.com",
        password="testpass123",
        name="Multi Creator",
        tos_accepted_at=timezone.now(),
    )
    other_user = User.objects.create_user(
        email="other-tenant@example.com",
        password="testpass123",
        name="Other Tenant",
        tos_accepted_at=timezone.now(),
    )
    org = user.org_memberships.first().organization
    org.workspaces.all().delete()
    other_org = other_user.org_memberships.first().organization
    other_org.workspaces.all().delete()

    ws_main = Workspace.objects.create(name="Main Studio", organization=org)
    ws_zero = Workspace.objects.create(name="Zero Channel Lab", organization=org)
    ws_viewer = Workspace.objects.create(name="Client ReadOnly", organization=org)
    ws_unselected = Workspace.objects.create(name="Excluded Sandbox", organization=org)
    ws_foreign = Workspace.objects.create(name="Foreign Workspace", organization=other_org)

    for ws, role in (
        (ws_main, WorkspaceMembership.WorkspaceRole.OWNER),
        (ws_zero, WorkspaceMembership.WorkspaceRole.OWNER),
        (ws_viewer, WorkspaceMembership.WorkspaceRole.VIEWER),
        (ws_unselected, WorkspaceMembership.WorkspaceRole.OWNER),
    ):
        WorkspaceMembership.objects.create(user=user, workspace=ws, workspace_role=role)

    WorkspaceMembership.objects.create(
        user=other_user,
        workspace=ws_foreign,
        workspace_role=WorkspaceMembership.WorkspaceRole.OWNER,
    )

    sa_yt = SocialAccount.objects.create(
        workspace=ws_main,
        platform="youtube",
        account_platform_id="yt-main",
        account_name="Main YouTube",
        connection_status="connected",
    )
    sa_x_unlisted = SocialAccount.objects.create(
        workspace=ws_main,
        platform="twitter",
        account_platform_id="x-unlisted",
        account_name="Unlisted X",
        connection_status="connected",
    )
    sa_viewer = SocialAccount.objects.create(
        workspace=ws_viewer,
        platform="linkedin_personal",
        account_platform_id="li-viewer",
        account_name="Client LinkedIn",
        connection_status="connected",
    )
    sa_foreign = SocialAccount.objects.create(
        workspace=ws_foreign,
        platform="youtube",
        account_platform_id="yt-foreign",
        account_name="Foreign YouTube",
        connection_status="connected",
    )

    IdeaGroup.objects.create(workspace=ws_main, name="Backlog", position=0)
    IdeaGroup.objects.create(workspace=ws_main, name="Production", position=1)
    IdeaGroup.objects.create(workspace=ws_zero, name="Concepts", position=0)

    return {
        "user": user,
        "other_user": other_user,
        "org": org,
        "other_org": other_org,
        "ws_main": ws_main,
        "ws_zero": ws_zero,
        "ws_viewer": ws_viewer,
        "ws_unselected": ws_unselected,
        "ws_foreign": ws_foreign,
        "sa_yt": sa_yt,
        "sa_x_unlisted": sa_x_unlisted,
        "sa_viewer": sa_viewer,
        "sa_foreign": sa_foreign,
    }


def _client_for_token(token: str) -> _SecureClient:
    return _SecureClient(HTTP_AUTHORIZATION=f"Bearer {token}")


# ---------------------------------------------------------------------------
# Protocol: Capabilities, 58 Tools & Annotations, Resources, Prompts
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestMcpProtocolSurface:
    def test_initialize_tools_resources_and_prompts_capabilities(self, env_setup):
        issued = key_services.issue_api_key(
            organization=env_setup["org"],
            scope_mode=ApiKey.ScopeMode.ALL_WORKSPACES,
            account_scope=ApiKey.AccountScope.ALLOWLIST,
            social_accounts=[env_setup["sa_yt"]],
            issued_by=env_setup["user"],
            name="Studio All",
            permissions=list(PERMISSION_KEYS),
        )
        c = _client_for_token(issued.plaintext_token)

        st, init_body = _mcp(c, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {}})
        assert st == 200
        caps = init_body["result"]["capabilities"]
        assert "tools" in caps
        assert "resources" in caps
        assert "prompts" in caps
        assert init_body["result"]["serverInfo"]["version"] == "2.0.0"

        st, tools_body = _mcp(c, "tools/list")
        assert st == 200
        tools = tools_body["result"]["tools"]
        assert len(tools) == 61
        for t in tools:
            ann = t["annotations"]
            assert {"title", "readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"} <= set(ann)

        st, res_body = _mcp(c, "resources/list")
        assert st == 200
        uris = {r["uri"] for r in res_body["result"]["resources"]}
        assert {"punchypea://workspaces", "punchypea://agenda/cross-workspace", "punchypea://shot-providers"} <= uris

        st, tpl_body = _mcp(c, "resources/templates/list")
        assert st == 200
        tpls = {t["uriTemplate"] for t in tpl_body["result"]["resourceTemplates"]}
        assert "punchypea://workspaces/{workspace_id}/boards/{board_id}/markdown" in tpls

        st, prompts_body = _mcp(c, "prompts/list")
        assert st == 200
        prompt_names = {p["name"] for p in prompts_body["result"]["prompts"]}
        assert prompt_names == {
            "plan_video_from_brief",
            "weekly_cross_workspace_roundup",
            "build_shot_moodboard",
            "repurpose_top_post",
            "triage_approvals_and_inbox",
        }

        st, p_get = _mcp(
            c,
            "prompts/get",
            {
                "name": "plan_video_from_brief",
                "arguments": {"topic": "Neon Alley Short", "workspace_slug": "main-studio"},
            },
        )
        assert st == 200
        assert "youtube_preproduction" in p_get["result"]["messages"][0]["content"]["text"]

        st, p_missing = _mcp(c, "prompts/get", {"name": "plan_video_from_brief", "arguments": {}})
        assert st == 200 and "error" in p_missing


# ---------------------------------------------------------------------------
# Multi-Workspace Scoping, RBAC Intersection, Zero-Account & Cross-Tenant Isolation
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestMultiWorkspaceScopingAndIsolation:
    def test_selected_workspaces_isolates_siblings_and_foreign_tenants(self, env_setup):
        issued = key_services.issue_api_key(
            organization=env_setup["org"],
            workspaces=[env_setup["ws_main"], env_setup["ws_viewer"]],
            scope_mode=ApiKey.ScopeMode.SELECTED_WORKSPACES,
            account_scope=ApiKey.AccountScope.ALLOWLIST,
            social_accounts=[env_setup["sa_yt"], env_setup["sa_viewer"]],
            issued_by=env_setup["user"],
            name="Selected Dual Role",
            permissions=list(PERMISSION_KEYS),
        )
        c = _client_for_token(issued.plaintext_token)

        ok, ws_res = _call_tool(c, "list_workspaces")
        assert ok
        ws_ids = {w["id"] for w in ws_res["workspaces"]}
        assert ws_ids == {str(env_setup["ws_main"].id), str(env_setup["ws_viewer"].id)}
        assert str(env_setup["ws_unselected"].id) not in ws_ids
        assert str(env_setup["ws_foreign"].id) not in ws_ids

        # Mixed-role RBAC: User is ADMIN in ws_main and VIEWER in ws_viewer.
        by_id = {w["id"]: w for w in ws_res["workspaces"]}
        assert by_id[str(env_setup["ws_main"].id)]["effective_permissions"]["create_posts"] is True
        assert by_id[str(env_setup["ws_viewer"].id)]["effective_permissions"]["create_posts"] is False

        # Ambiguous create without workspace_id fails safely with helpful guidance.
        ok, err = _call_tool(c, "create_board", {"title": "Ambiguous"})
        assert not ok
        assert "multiple workspaces" in err["message"].lower()

        # Mutating ws_viewer (VIEWER role) is rejected despite key holding create_posts globally.
        ok, err = _call_tool(
            c,
            "create_board",
            {"workspace_id": str(env_setup["ws_viewer"].id), "title": "Blocked Board"},
        )
        assert not ok
        assert "permission denied: create_posts" in err["message"].lower()

        # Mutating ws_main via workspace_slug works seamlessly.
        ok, created = _call_tool(
            c,
            "create_board",
            {"workspace_slug": "main-studio", "title": "Slug Board"},
        )
        assert ok
        assert created["board"]["title"] == "Slug Board"

        # Mixed-role internal_notes isolation in list_posts: visible in ws_main, redacted in ws_viewer.
        Post.objects.create(
            workspace=env_setup["ws_main"],
            title="Admin Post",
            caption="Admin Caption",
            internal_notes="Top Secret Notes",
        )
        p_main = Post.objects.filter(workspace=env_setup["ws_main"]).first()
        PlatformPost.objects.create(post=p_main, social_account=env_setup["sa_yt"])

        p_view = Post.objects.create(
            workspace=env_setup["ws_viewer"],
            title="Viewer Post",
            caption="Viewer Caption",
            internal_notes="Must Redact",
        )
        PlatformPost.objects.create(post=p_view, social_account=env_setup["sa_viewer"])

        ok, posts_res = _call_tool(c, "list_posts")
        assert ok
        by_post = {p["id"]: p for p in posts_res["posts"]}
        assert by_post[str(p_main.id)]["internal_notes"] == "Top Secret Notes"
        assert by_post[str(p_view.id)]["internal_notes"] == ""

        # Foreign board/idea/post resource read fails closed as "Resource not found".
        foreign_board = Board.objects.create(workspace=env_setup["ws_foreign"], title="Secret Foreign")
        st, r_err = _mcp(
            c,
            "resources/read",
            {"uri": f"punchypea://workspaces/{env_setup['ws_foreign'].id}/boards/{foreign_board.id}"},
        )
        assert st == 200 and "error" in r_err
        assert "not found" in r_err["error"]["message"].lower()

    def test_all_workspaces_dynamic_membership_lifecycle(self, env_setup):
        issued = key_services.issue_api_key(
            organization=env_setup["org"],
            scope_mode=ApiKey.ScopeMode.ALL_WORKSPACES,
            account_scope=ApiKey.AccountScope.WORKSPACE_ONLY,
            issued_by=env_setup["user"],
            name="Dynamic Org Bot",
            permissions=["create_posts", "view_analytics"],
        )
        c = _client_for_token(issued.plaintext_token)

        # Create a brand new workspace and grant issuer ADMIN membership -> automatically discovered!
        ws_brand_new = Workspace.objects.create(name="Brand New Studio", organization=env_setup["org"])
        m = WorkspaceMembership.objects.create(
            user=env_setup["user"],
            workspace=ws_brand_new,
            workspace_role=WorkspaceMembership.WorkspaceRole.OWNER,
        )
        ok, ws_res = _call_tool(c, "list_workspaces")
        assert ok
        assert str(ws_brand_new.id) in {w["id"] for w in ws_res["workspaces"]}

        # Remove membership -> immediately vanishes from scope!
        m.delete()
        ok, ws_res2 = _call_tool(c, "list_workspaces")
        assert ok
        assert str(ws_brand_new.id) not in {w["id"] for w in ws_res2["workspaces"]}

    def test_zero_account_workspace_only_workflow_and_channel_guardrail(self, env_setup):
        issued = key_services.issue_api_key(
            workspace=env_setup["ws_zero"],
            scope_mode=ApiKey.ScopeMode.SINGLE_WORKSPACE,
            account_scope=ApiKey.AccountScope.WORKSPACE_ONLY,
            issued_by=env_setup["user"],
            name="Zero Account Key",
            permissions=["create_posts", "upload_media"],
        )
        c = _client_for_token(issued.plaintext_token)

        # 0 social accounts connected — still accesses workspaces, boards, ideas, calendar, promote!
        ok, overview = _call_tool(c, "get_workspace_overview")
        assert ok and overview["workspace"]["accounts_count"] == 0

        ok, b_res = _call_tool(
            c,
            "create_board",
            {"title": "Zero Channel Pre-Prod", "template_key": "youtube_preproduction"},
        )
        assert ok
        board_id = b_res["board"]["id"]

        ok, promo = _call_tool(c, "promote_board_to_post", {"board_id": board_id})
        assert ok
        # Zero PlatformPosts attached since key is workspace_only.
        assert promo["post"]["platform_posts"] == []

        # Account-scoped tools reject non-allowlisted social_account_id and queues return [].
        ok, err = _call_tool(c, "create_draft", {"social_account_id": str(env_setup["sa_yt"].id), "caption": "x"})
        assert not ok
        assert "allowlist" in err["message"].lower()

        ok, queues = _call_tool(c, "list_queues")
        assert ok and queues["queues"] == []


# ---------------------------------------------------------------------------
# End-to-End Workflows: Canvas, Shot Clipper, Ideas, Update Draft, Calendar, Approvals, Intelligence
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestStudioDomainToolsE2E:
    def test_boards_shots_clipper_ideas_and_draft_edit_flow(self, env_setup):
        # Note: sa_yt is allowlisted, sa_x_unlisted is NOT allowlisted on ws_main!
        issued = key_services.issue_api_key(
            workspace=env_setup["ws_main"],
            social_accounts=[env_setup["sa_yt"]],
            issued_by=env_setup["user"],
            name="Creator Pipeline",
            permissions=list(PERMISSION_KEYS),
        )
        c = _client_for_token(issued.plaintext_token)

        # 1. Templates & Board CRUD
        ok, tpls = _call_tool(c, "list_board_templates")
        assert ok and len(tpls["templates"]) >= 3

        ok, created = _call_tool(
            c,
            "create_board",
            {"title": "Docuseries Ep 1", "description": "Opening hook", "template_key": "blank"},
        )
        assert ok
        board_id = created["board"]["id"]

        ok, col_res = _call_tool(
            c,
            "create_board_item",
            {"board_id": board_id, "kind": "column", "title": "Act I", "x": 100, "y": 100},
        )
        assert ok
        col_id = col_res["item"]["id"]

        ok, note_res = _call_tool(
            c,
            "create_board_item",
            {
                "board_id": board_id,
                "kind": "note",
                "title": "Cold Open Script",
                "parent_column_id": col_id,
                "payload": {"body": "Rain hits the neon pavement.", "variant": "script"},
            },
        )
        assert ok
        note_id = note_res["item"]["id"]

        ok, link_res = _call_tool(
            c,
            "create_board_item",
            {
                "board_id": board_id,
                "kind": "checklist",
                "title": "Camera Gear",
                "x": 450,
                "y": 120,
                "payload": {"items": [{"text": "35mm Anamorphic", "done": True}]},
            },
        )
        assert ok
        check_id = link_res["item"]["id"]

        ok, edge_res = _call_tool(
            c,
            "create_board_edge",
            {"board_id": board_id, "from_item_id": note_id, "to_item_id": check_id, "label": "prepares"},
        )
        assert ok
        edge_id = edge_res["edge"]["id"]

        # Deleting column detaches child card safely onto canvas!
        ok, _ = _call_tool(c, "delete_board_item", {"board_id": board_id, "item_id": col_id})
        assert ok
        ok, board_md = _call_tool(c, "get_board", {"board_id": board_id, "format": "both"})
        assert ok
        assert "Cold Open Script" in board_md["markdown"]
        assert any(it["id"] == note_id and it["parent_column_id"] is None for it in board_md["items"])

        # Resource read markdown matches!
        st, r_md = _mcp(
            c,
            "resources/read",
            {"uri": f"punchypea://workspaces/{env_setup['ws_main'].id}/boards/{board_id}/markdown"},
        )
        assert st == 200
        assert r_md["result"]["contents"][0]["mimeType"] == "text/markdown"
        assert "Cold Open Script" in r_md["result"]["contents"][0]["text"]

        # Delete edge & update item
        ok, _ = _call_tool(c, "delete_board_edge", {"board_id": board_id, "edge_id": edge_id})
        assert ok
        ok, _ = _call_tool(c, "update_board_item", {"board_id": board_id, "item_id": note_id, "title": "Updated Hook"})
        assert ok

        # 2. Shot Inspiration Search + Clip with MediaAsset
        ok, search_shots = _call_tool(c, "search_shot_inspiration", {"query": "neon", "provider": "curated"})
        assert ok and len(search_shots["results"]) >= 1

        asset = MediaAsset.objects.create(
            organization=env_setup["org"],
            workspace=env_setup["ws_main"],
            file=SimpleUploadedFile("frame.png", TINY_PNG, content_type="image/png"),
            filename="frame.png",
            file_size=len(TINY_PNG),
            mime_type="image/png",
            media_type=MediaAsset.MediaType.IMAGE,
            processing_status=MediaAsset.ProcessingStatus.COMPLETED,
        )
        ok, clipped = _call_tool(
            c,
            "clip_shot_to_board",
            {
                "board_id": board_id,
                "title": "Rainy Alley Grade",
                "media_asset_id": str(asset.id),
                "meta": {"lighting": "Neon rim", "lens": "35mm"},
                "tags": ["noir", "night"],
            },
        )
        assert ok
        assert clipped["board_item"]["kind"] == "shot_ref"
        assert "palette" not in clipped
        assert clipped["board_item"]["payload"]["meta"]["lighting"] == "Neon rim"

        # 3. Board -> Idea -> Promote to Draft Post -> Verify sa_x_unlisted NOT attached!
        ok, synced_idea = _call_tool(c, "board_to_idea", {"board_id": board_id, "group": "Production"})
        assert ok
        assert synced_idea["idea"]["group"] == "Production"

        ok, promo = _call_tool(c, "promote_board_to_post", {"board_id": board_id})
        assert ok
        post_id = promo["post"]["id"]
        attached_sa_ids = {pp["social_account_id"] for pp in promo["post"]["platform_posts"]}
        assert attached_sa_ids == {str(env_setup["sa_yt"].id)}
        assert str(env_setup["sa_x_unlisted"].id) not in attached_sa_ids

        # 4. update_draft updates copy + media + tags atomically
        ok, edited = _call_tool(
            c,
            "update_draft",
            {
                "post_id": post_id,
                "title": "Neon Docu Cut",
                "caption": "Final polished cut.",
                "tags": ["documentary", "filmmaking"],
                "media_asset_ids": [str(asset.id)],
            },
        )
        assert ok
        assert edited["title"] == "Neon Docu Cut"
        assert edited["caption"] == "Final polished cut."

        # 5. Ideas direct CRUD + idea_to_board + convert_idea_to_post
        ok, groups_res = _call_tool(c, "list_idea_groups")
        assert ok and len(groups_res["groups"]) >= 2

        ok, idea_new = _call_tool(
            c,
            "create_idea",
            {"title": "Lens Comparison", "description": "35mm vs 50mm", "tags": ["optics"]},
        )
        assert ok
        idea_id = idea_new["id"]
        ok, _ = _call_tool(c, "update_idea", {"idea_id": idea_id, "group": "Production"})
        assert ok
        ok, _ = _call_tool(c, "get_idea", {"idea_id": idea_id})
        assert ok
        ok, seeded_board = _call_tool(c, "idea_to_board", {"idea_id": idea_id})
        assert ok and seeded_board["created"] is True
        ok, converted = _call_tool(c, "convert_idea_to_post", {"idea_id": idea_id})
        assert ok
        assert {pp["social_account_id"] for pp in converted["post"]["platform_posts"]} == {str(env_setup["sa_yt"].id)}
        ok, _ = _call_tool(c, "delete_idea", {"idea_id": idea_id})
        assert ok

    def test_calendar_queues_approvals_intelligence_and_rest_workspaces(self, env_setup, settings):
        issued = key_services.issue_api_key(
            organization=env_setup["org"],
            workspaces=[env_setup["ws_main"], env_setup["ws_zero"]],
            scope_mode=ApiKey.ScopeMode.SELECTED_WORKSPACES,
            account_scope=ApiKey.AccountScope.ALLOWLIST,
            social_accounts=[env_setup["sa_yt"]],
            issued_by=env_setup["user"],
            name="Ops & Intel Key",
            permissions=list(PERMISSION_KEYS),
        )
        c = _client_for_token(issued.plaintext_token)

        # Queue & PostingSlot
        queue = Queue.objects.create(
            workspace=env_setup["ws_main"], name="YT Main Queue", social_account=env_setup["sa_yt"]
        )
        today_weekday = timezone.now().weekday()
        for day_offset in range(7):
            PostingSlot.objects.create(
                social_account=env_setup["sa_yt"],
                day_of_week=(today_weekday + day_offset) % 7,
                time=time(18, 0),
                is_active=True,
            )

        ok, draft = _call_tool(
            c,
            "create_draft",
            {
                "social_account_id": str(env_setup["sa_yt"].id),
                "title": "Queued Video",
                "caption": "Episode drop!",
            },
        )
        assert ok
        post_id = draft["id"]
        # Attach a media asset? Wait: sa_yt (youtube) requires_video in publishability check if checked. Let's test approval flow cleanly + calendar event + enqueue on video asset!
        vid = MediaAsset.objects.create(
            organization=env_setup["org"],
            workspace=env_setup["ws_main"],
            file=SimpleUploadedFile("clip.mp4", b"\x00\x00\x00\x18ftypmp42", content_type="video/mp4"),
            filename="clip.mp4",
            file_size=12,
            mime_type="video/mp4",
            media_type=MediaAsset.MediaType.VIDEO,
            processing_status=MediaAsset.ProcessingStatus.COMPLETED,
        )
        ok, _ = _call_tool(c, "update_draft", {"post_id": post_id, "media_asset_ids": [str(vid.id)]})
        assert ok

        ok, queues = _call_tool(c, "list_queues")
        assert ok and len(queues["queues"]) == 1 and queues["queues"][0]["id"] == str(queue.id)

        ok, enq = _call_tool(c, "enqueue_post", {"post_id": post_id, "queue_id": str(queue.id)})
        assert ok and enq["assigned_slot"] is not None

        # Calendar event + cross-workspace agenda + search
        ev_date = (timezone.now().date() + timedelta(days=2)).isoformat()
        ok, ev = _call_tool(
            c,
            "create_calendar_event",
            {"workspace_slug": "zero-channel-lab", "title": "Studio Filming Day", "start_date": ev_date},
        )
        assert ok
        assert ev["workspace_id"] == str(env_setup["ws_zero"].id)

        ok, agenda = _call_tool(c, "get_calendar_agenda")
        assert ok
        assert any(e["title"] == "Studio Filming Day" for e in agenda["events"])
        assert any(p["post"]["id"] == post_id for p in agenda["posts"])

        ok, cross = _call_tool(c, "get_cross_workspace_agenda", {"days": 14})
        assert ok and cross["workspace_count"] == 2

        ok, search = _call_tool(c, "search_workspace_content", {"query": "Episode"})
        assert ok and any(p["id"] == post_id for p in search["posts"])

        # Approvals & Comments on a second draft
        ok, draft2 = _call_tool(
            c,
            "create_draft",
            {
                "social_account_id": str(env_setup["sa_yt"].id),
                "title": "Review Candidate",
                "caption": "Ready for QA",
                "media_asset_ids": [str(vid.id)],
            },
        )
        assert ok
        p2_id = draft2["id"]
        ok, _ = _call_tool(c, "submit_post_for_review", {"post_id": p2_id})
        assert ok
        ok, q_res = _call_tool(c, "list_approval_queue")
        assert ok and any(item["post"]["id"] == p2_id for item in q_res["items"])
        ok, comment = _call_tool(
            c,
            "add_post_comment",
            {"post_id": p2_id, "body": "Sound levels look crisp!", "visibility": "internal"},
        )
        assert ok and comment["visibility"] == "internal"
        ok, reviewed = _call_tool(
            c,
            "review_post",
            {"post_id": p2_id, "decision": "approve", "comment": "Ship it!"},
        )
        assert ok and reviewed["post"]["platform_posts"][0]["status"] == "approved"

        # Intelligence Status & Mocked Analysis
        settings.INTELLIGENCE_ENABLED = True
        IntelligenceSubscription.objects.create(
            organization=env_setup["org"],
            status=IntelligenceSubscription.Status.ACTIVE,
            plan_slug="creator-pro",
            intelligence_api_key="bb_test_secret_intel_key",
        )
        ok, intel_st = _call_tool(c, "get_intelligence_status")
        assert ok and intel_st["ready"] is True
        assert "bb_test_secret_intel_key" not in json.dumps(intel_st)

        with patch(
            "apps.intelligence.services.client.IntelligenceAPIClient.score_packaging", return_value={"score": 92}
        ):
            ok, intel_res = _call_tool(
                c,
                "intelligence_analyze",
                {"operation": "score_packaging", "title": "Why Lighting Changes Everything"},
            )
        assert ok and intel_res["result"]["score"] == 92
        assert IntelligenceUsageEvent.objects.filter(
            organization=env_setup["org"], endpoint="mcp:score_packaging"
        ).exists()

        # REST /api/v1/workspaces/ + multi-workspace /me/ & ?workspace_id=
        r_ws = c.get("/api/v1/workspaces/")
        assert r_ws.status_code == 200
        assert len(r_ws.json()["workspaces"]) == 2
        r_me = c.get("/api/v1/me/")
        assert r_me.status_code == 200
        assert r_me.json()["scope_mode"] == "selected_workspaces"
        assert len(r_me.json()["accessible_workspaces"]) == 2
        r_ideas = c.get(f"/api/v1/ideas/?workspace_id={env_setup['ws_zero'].id}")
        assert r_ideas.status_code == 200
        # Missing workspace_id on multi-workspace ideas REST create fails cleanly (422)
        r_ideas_err = c.post(
            "/api/v1/ideas/",
            data=json.dumps({"title": "Ambiguous"}),
            content_type="application/json",
        )
        assert r_ideas_err.status_code == 422

    def test_oauth_multi_workspace_discovery_and_mixed_rbac(self, env_setup):
        from oauth2_provider.models import get_access_token_model, get_application_model

        app = get_application_model().objects.create(
            name="Claude Studio",
            client_type="public",
            authorization_grant_type="authorization-code",
            redirect_uris="https://claude.ai/api/mcp/auth_callback",
        )
        raw_tok = "oauth-multi-ws-tok-123"
        get_access_token_model().objects.create(
            user=env_setup["user"],
            application=app,
            token=raw_tok,
            scope="mcp",
            expires=timezone.now() + timedelta(hours=1),
        )
        c = _client_for_token(raw_tok)

        # OAuth caller sees all 4 accessible workspaces (never foreign org).
        ok, ws_res = _call_tool(c, "list_workspaces")
        assert ok
        ws_ids = {w["id"] for w in ws_res["workspaces"]}
        assert ws_ids == {
            str(env_setup["ws_main"].id),
            str(env_setup["ws_zero"].id),
            str(env_setup["ws_viewer"].id),
            str(env_setup["ws_unselected"].id),
        }
        assert str(env_setup["ws_foreign"].id) not in ws_ids

        # OAuth defaults to active workspace unless targeted, and can explicitly target ws_zero!
        ok, b_zero = _call_tool(c, "create_board", {"workspace_slug": "zero-channel-lab", "title": "OAuth Zero Board"})
        assert ok and b_zero["board"]["workspace_id"] == str(env_setup["ws_zero"].id)

        # OAuth caller cannot mutate viewer workspace
        ok, err = _call_tool(
            c,
            "create_board",
            {"workspace_id": str(env_setup["ws_viewer"].id), "title": "Blocked OAuth"},
        )
        assert not ok and "permission denied: create_posts" in err["message"].lower()
