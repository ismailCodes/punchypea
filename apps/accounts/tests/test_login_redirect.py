"""Regression tests for login error rendering, post-login redirects, and rate-limit feedback."""

import pytest
from django.core.cache import cache
from django.urls import reverse

from apps.members.models import WorkspaceMembership
from apps.workspaces.models import Workspace


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.mark.django_db
class TestLoginRedirectAndErrors:
    def test_invalid_password_renders_visible_alert_error(self, client, user):
        response = client.post(
            reverse("account_login"),
            {"login": user.email, "password": "wrong-password"},
        )
        assert response.status_code == 200
        html = response.content.decode()
        assert 'class="alert-error"' in html
        assert "not correct" in html.lower() or "incorrect" in html.lower()

    def test_valid_login_with_next_redirects_to_next(self, client, user, organization):
        ws = Workspace.objects.create(organization=organization, name="Creative Studio")
        WorkspaceMembership.objects.create(
            user=user,
            workspace=ws,
            workspace_role=WorkspaceMembership.WorkspaceRole.OWNER,
        )
        target = reverse("boards:board_list", kwargs={"workspace_id": ws.id})

        response = client.post(
            reverse("account_login"),
            {"login": user.email, "password": "testpass123", "next": target},
        )
        assert response.status_code == 302
        assert response["Location"] == target

    def test_valid_login_without_next_redirects_to_workspace_calendar(self, client, org_owner, organization):
        ws = Workspace.objects.create(organization=organization, name="Creative Studio")
        WorkspaceMembership.objects.create(
            user=org_owner,
            workspace=ws,
            workspace_role=WorkspaceMembership.WorkspaceRole.OWNER,
        )
        org_owner.last_workspace_id = ws.id
        org_owner.save(update_fields=["last_workspace_id"])

        response = client.post(
            reverse("account_login"),
            {"login": org_owner.email, "password": "testpass123"},
        )
        assert response.status_code == 302
        assert response["Location"] == "/"

        dash_resp = client.get(response["Location"])
        assert dash_resp.status_code == 302
        assert dash_resp["Location"] == reverse("calendar:calendar", kwargs={"workspace_id": ws.id})

    def test_rate_limited_login_renders_visible_error(self, client, user):
        login_url = reverse("account_login")
        for _ in range(5):
            client.post(login_url, {"login": user.email, "password": "wrong-password"})

        # Even with the right password inside the lockout window, allauth blocks and
        # login.html must show the rate-limit error banner instead of silently reloading.
        response = client.post(login_url, {"login": user.email, "password": "testpass123"})
        assert response.status_code == 200
        html = response.content.decode()
        assert 'class="alert-error"' in html
        assert "too many failed login attempts" in html.lower()
