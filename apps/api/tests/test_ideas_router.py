from __future__ import annotations

import json

import pytest
from django.test import Client, override_settings
from django.utils import timezone

from apps.api_keys import services
from apps.composer.models import Idea, IdeaGroup
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.social_accounts.models import SocialAccount


class _SecureClient(Client):
    def generic(self, method, path, *args, **kwargs):
        kwargs["secure"] = True
        return super().generic(method, path, *args, **kwargs)


@pytest.fixture
def api_setup(db):
    from apps.accounts.models import User
    from apps.organizations.models import Organization
    from apps.workspaces.models import Workspace

    user = User.objects.create_user(
        email="ideas-agent@example.com",
        password="testpass123",
        name="Ideas Agent",
        tos_accepted_at=timezone.now(),
    )
    org = Organization.objects.create(name="Org")
    ws = Workspace.objects.create(name="Workspace", organization=org)
    other_ws = Workspace.objects.create(name="Other", organization=org)
    OrgMembership.objects.create(user=user, organization=org, org_role=OrgMembership.OrgRole.OWNER)
    WorkspaceMembership.objects.create(user=user, workspace=ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER)

    g_backlog = IdeaGroup.objects.create(workspace=ws, name="Backlog", position=0)
    g_ready = IdeaGroup.objects.create(workspace=ws, name="Ready", position=1)
    IdeaGroup.objects.create(workspace=other_ws, name="Foreign", position=0)
    account = SocialAccount.objects.create(
        workspace=ws,
        platform="youtube",
        account_platform_id="UC-ideas",
        account_name="Ideas Channel",
        connection_status=SocialAccount.ConnectionStatus.CONNECTED,
    )

    issued = services.issue_api_key(
        workspace=ws,
        social_accounts=[account],
        name="ideas-full",
        issued_by=user,
        permissions=["create_posts"],
    )
    readonly = services.issue_api_key(
        workspace=ws,
        social_accounts=[account],
        name="ideas-ro",
        issued_by=user,
        permissions=["view_analytics"],
    )
    return {
        "user": user,
        "ws": ws,
        "other_ws": other_ws,
        "backlog": g_backlog,
        "ready": g_ready,
        "token": issued.plaintext_token,
        "ro_token": readonly.plaintext_token,
    }


def _headers(token: str) -> dict[str, str]:
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


@pytest.mark.django_db
def test_ideas_crud_and_filters(api_setup):
    client = _SecureClient()
    headers = _headers(api_setup["token"])

    # List columns
    r = client.get("/api/v1/ideas/groups/", **headers)
    assert r.status_code == 200
    assert [g["name"] for g in r.json()] == ["Backlog", "Ready"]

    # Create idea by column name
    r = client.post(
        "/api/v1/ideas/",
        data=json.dumps(
            {
                "title": "Deep dive reel",
                "description": "## Brief\nRecord studio walkthrough",
                "tags": ["  tutorial ", ""],
                "group": "backlog",
            }
        ),
        content_type="application/json",
        **headers,
    )
    assert r.status_code == 201
    created = r.json()
    assert created["group"] == "Backlog"
    assert created["tags"] == ["tutorial"]
    idea_id = created["id"]

    # Retrieve
    r = client.get(f"/api/v1/ideas/{idea_id}", **headers)
    assert r.status_code == 200
    assert r.json()["title"] == "Deep dive reel"

    # List with filters
    r = client.get("/api/v1/ideas/?group=Backlog&tag=tutorial", **headers)
    assert r.status_code == 200
    assert len(r.json()) == 1

    # Patch title + move to Ready
    r = client.patch(
        f"/api/v1/ideas/{idea_id}",
        data=json.dumps({"title": "Updated reel", "group": "Ready"}),
        content_type="application/json",
        **headers,
    )
    assert r.status_code == 200
    assert r.json()["title"] == "Updated reel"
    assert r.json()["group"] == "Ready"


@pytest.mark.django_db
def test_ideas_write_requires_create_posts_and_respects_column_gate(api_setup):
    client = _SecureClient()
    ro_headers = _headers(api_setup["ro_token"])
    rw_headers = _headers(api_setup["token"])

    r = client.post(
        "/api/v1/ideas/",
        data=json.dumps({"title": "Denied"}),
        content_type="application/json",
        **ro_headers,
    )
    assert r.status_code == 403

    with override_settings(
        IDEA_GATE_WORKSPACES=[str(api_setup["ws"].id)],
        IDEA_GATE_COLUMN="Ready",
        IDEA_GATE_REQUIRED_SECTIONS=["Brief"],
    ):
        r = client.post(
            "/api/v1/ideas/",
            data=json.dumps({"title": "Blocked", "description": "Incomplete", "group": "Ready"}),
            content_type="application/json",
            **rw_headers,
        )
        assert r.status_code == 409

        # Create in Backlog then block PATCH move to Ready
        idea = Idea.objects.create(
            workspace=api_setup["ws"],
            author=api_setup["user"],
            group=api_setup["backlog"],
            title="Queued",
            description="No brief yet",
        )
        r = client.patch(
            f"/api/v1/ideas/{idea.id}",
            data=json.dumps({"group": "Ready"}),
            content_type="application/json",
            **rw_headers,
        )
        assert r.status_code == 409
