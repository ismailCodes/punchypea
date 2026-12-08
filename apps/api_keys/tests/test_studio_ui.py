"""Tests for the MCP & AI Studio Web UI (multi-workspace keys, 0-account issuance, Explorer, Sandbox)."""

from __future__ import annotations

import json

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.api_keys.models import ApiKey
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace


@pytest.fixture
def studio_env(db):
    from apps.accounts.models import User

    admin = User.objects.create_user(
        email="studio-admin@example.com",
        password="testpass123",
        name="Studio Admin",
        tos_accepted_at=timezone.now(),
    )
    member = User.objects.create_user(
        email="studio-member@example.com",
        password="testpass123",
        name="Studio Member",
        tos_accepted_at=timezone.now(),
    )
    other_owner = User.objects.create_user(
        email="studio-other@example.com",
        password="testpass123",
        name="Other Org Owner",
        tos_accepted_at=timezone.now(),
    )
    org = admin.org_memberships.first().organization
    org.workspaces.all().delete()
    other_org = other_owner.org_memberships.first().organization
    other_org.workspaces.all().delete()

    m_member = member.org_memberships.first()
    m_member.org_role = OrgMembership.OrgRole.MEMBER
    m_member.save(update_fields=["org_role"])

    ws_connected = Workspace.objects.create(name="Flagship Studio", organization=org)
    ws_zero = Workspace.objects.create(name="Zero Channel Workspace", organization=org)
    ws_other_org = Workspace.objects.create(name="Foreign Org Workspace", organization=other_org)

    for ws in (ws_connected, ws_zero):
        WorkspaceMembership.objects.create(
            user=admin, workspace=ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )
        WorkspaceMembership.objects.create(
            user=member, workspace=ws, workspace_role=WorkspaceMembership.WorkspaceRole.EDITOR
        )
    WorkspaceMembership.objects.create(
        user=other_owner, workspace=ws_other_org, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
    )

    sa = SocialAccount.objects.create(
        workspace=ws_connected,
        platform="youtube",
        account_platform_id="yt-studio",
        account_name="Flagship YouTube",
        connection_status="connected",
    )
    return {
        "admin": admin,
        "member": member,
        "org": org,
        "other_org": other_org,
        "ws_connected": ws_connected,
        "ws_zero": ws_zero,
        "ws_other_org": ws_other_org,
        "sa": sa,
    }


def _logged_client(user, org) -> Client:
    c = Client()
    c.force_login(user)
    s = c.session
    s["current_org_id"] = str(org.id)
    s.save()
    return c


@pytest.mark.django_db
class TestMcpStudioMultiWorkspaceUI:
    def test_studio_page_renders_catalog_endpoints_and_configs(self, studio_env):
        client = _logged_client(studio_env["admin"], studio_env["org"])
        r = client.get(reverse("api_keys:list"))
        assert r.status_code == 200
        html = r.content.decode("utf-8")

        assert "MCP &amp; AI Studio" in html
        assert "API Keys" in html
        assert "/api/v1/mcp/" in html
        assert "/.well-known/oauth-protected-resource" in html
        assert "list_workspaces" in html
        assert "clip_shot_to_board" in html
        assert "plan_video_from_brief" in html
        assert "punchypea://workspaces" in html
        assert "mcp_studio.js" in html

    def test_issue_selected_workspaces_and_zero_account_key(self, studio_env):
        client = _logged_client(studio_env["admin"], studio_env["org"])
        r = client.post(
            reverse("api_keys:issue"),
            {
                "name": "Canvas Multi-Workspace Bot",
                "scope_mode": "selected_workspaces",
                "workspace_ids": [str(studio_env["ws_connected"].id), str(studio_env["ws_zero"].id)],
                "account_scope": "workspace_only",
                "permissions": ["create_posts", "upload_media"],
            },
            follow=True,
        )
        assert r.status_code == 200
        html = r.content.decode("utf-8")
        assert "Save this token now." in html
        assert "bb_studio_" in html
        assert "Workspace data only" in html

        key = ApiKey.objects.get(name="Canvas Multi-Workspace Bot")
        assert key.scope_mode == ApiKey.ScopeMode.SELECTED_WORKSPACES
        assert key.account_scope == ApiKey.AccountScope.WORKSPACE_ONLY
        assert key.social_accounts.count() == 0
        assert set(key.workspaces.values_list("id", flat=True)) == {
            studio_env["ws_connected"].id,
            studio_env["ws_zero"].id,
        }

    def test_issue_all_workspaces_key_and_edit_and_revoke(self, studio_env):
        client = _logged_client(studio_env["admin"], studio_env["org"])
        r = client.post(
            reverse("api_keys:issue"),
            {
                "name": "Org Wide Director",
                "scope_mode": "all_workspaces",
                "account_scope": "allowlist",
                "social_account_ids": [str(studio_env["sa"].id)],
                "permissions": ["create_posts"],
            },
            follow=True,
        )
        assert r.status_code == 200
        key = ApiKey.objects.get(name="Org Wide Director")
        assert key.scope_mode == ApiKey.ScopeMode.ALL_WORKSPACES
        assert key.workspace is None
        assert list(key.social_accounts.values_list("id", flat=True)) == [studio_env["sa"].id]

        # Switch all_workspaces key to workspace_only via edit UI without crashing when key.workspace is None!
        r_edit = client.post(
            reverse("api_keys:edit", kwargs={"key_id": key.id}),
            {
                "account_scope": "workspace_only",
                "permissions": ["create_posts", "view_analytics"],
            },
        )
        assert r_edit.status_code == 302
        key.refresh_from_db()
        assert key.account_scope == ApiKey.AccountScope.WORKSPACE_ONLY
        assert key.social_accounts.count() == 0
        assert set(key.permissions) == {"create_posts", "view_analytics"}

        # Revoke key even when workspace is None!
        r_rev = client.post(reverse("api_keys:revoke", kwargs={"key_id": key.id}))
        assert r_rev.status_code == 302
        key.refresh_from_db()
        assert key.revoked_at is not None

    def test_workspace_options_partial_multi_and_all_modes(self, studio_env):
        client = _logged_client(studio_env["admin"], studio_env["org"])
        url = reverse("api_keys:workspace_options")

        r_sel = client.get(
            url,
            {
                "scope_mode": "selected_workspaces",
                "workspace_ids": [str(studio_env["ws_zero"].id)],
            },
        )
        assert r_sel.status_code == 200
        assert "Workspace data only" in r_sel.content.decode("utf-8")

        r_all = client.get(url, {"scope_mode": "all_workspaces"})
        assert r_all.status_code == 200
        html_all = r_all.content.decode("utf-8")
        assert "Flagship YouTube" in html_all
        assert "Flagship Studio" in html_all


@pytest.mark.django_db
class TestMcpStudioSandbox:
    def test_sandbox_executes_read_only_tools_and_resources_scoped_to_org(self, studio_env):
        client = _logged_client(studio_env["admin"], studio_env["org"])
        url = reverse("api_keys:sandbox")

        # Read-only tool list_workspaces only sees current org's workspaces (never ws_other_org).
        r = client.post(
            url,
            data=json.dumps({"mode": "tool", "tool_name": "list_workspaces", "arguments": {"include_counts": True}}),
            content_type="application/json",
        )
        assert r.status_code == 200
        data = r.json()
        assert data["ok"] is True
        ws_ids = {w["id"] for w in data["result"]["workspaces"]}
        assert ws_ids == {str(studio_env["ws_connected"].id), str(studio_env["ws_zero"].id)}
        assert str(studio_env["ws_other_org"].id) not in ws_ids

        # Read-only resource works cleanly
        r_res = client.post(
            url,
            data=json.dumps({"mode": "resource", "resource_uri": "punchypea://shot-providers"}),
            content_type="application/json",
        )
        assert r_res.status_code == 200 and r_res.json()["ok"] is True

        # Cross-org resource read rejected
        r_cross = client.post(
            url,
            data=json.dumps(
                {
                    "mode": "resource",
                    "resource_uri": f"punchypea://workspaces/{studio_env['ws_other_org'].id}/overview",
                }
            ),
            content_type="application/json",
        )
        assert r_cross.status_code == 422

    def test_sandbox_blocks_mutations_and_unauthorized_users(self, studio_env):
        client = _logged_client(studio_env["admin"], studio_env["org"])
        url = reverse("api_keys:sandbox")

        for mut_tool in ("create_draft", "create_board", "delete_board", "send_reply"):
            r = client.post(
                url,
                data=json.dumps({"mode": "tool", "tool_name": mut_tool, "arguments": {}}),
                content_type="application/json",
            )
            assert r.status_code == 403
            assert r.json()["ok"] is False

        # Member lacking manage_api_keys gets 403
        member_client = _logged_client(studio_env["member"], studio_env["org"])
        r_member = member_client.post(
            url,
            data=json.dumps({"mode": "tool", "tool_name": "list_workspaces", "arguments": {}}),
            content_type="application/json",
        )
        assert r_member.status_code == 403

        # Unauthenticated redirects to login
        anon_r = Client().post(
            url,
            data=json.dumps({"mode": "tool", "tool_name": "list_workspaces", "arguments": {}}),
            content_type="application/json",
        )
        assert anon_r.status_code == 302
