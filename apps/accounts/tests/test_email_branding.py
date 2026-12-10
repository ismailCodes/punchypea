"""Regression tests for PunchyPea branding in django_site and allauth emails."""

import pytest
from django.contrib.sites.models import Site
from django.core import mail
from django.urls import reverse

from apps.accounts.models import User


@pytest.mark.django_db
class TestSiteMigrationAndAuthEmailBranding:
    def test_site_id_1_uses_punchypea_not_brightbean(self):
        site = Site.objects.get(id=1)

        assert site.name == "PunchyPea"
        assert "brightbean" not in site.name.lower()
        assert "brightbean" not in site.domain.lower()

    def test_password_reset_key_email_has_no_brightbean_branding(self, client, settings):
        settings.APP_URL = "https://pp-preview.studio.doublebr.me"
        User.objects.create_user(email="existing@example.com", password="test-password-123")

        response = client.post(
            reverse("account_reset_password"),
            {"email": "existing@example.com"},
            REMOTE_ADDR="10.99.0.1",
        )

        assert response.status_code == 302
        assert len(mail.outbox) == 1
        msg = mail.outbox[0]
        combined = f"{msg.subject}\n{msg.body}"
        assert "Hello from PunchyPea!" in msg.body
        assert "Thank you for using PunchyPea!" in msg.body
        assert "https://pp-preview.studio.doublebr.me" in msg.body
        assert "brightbean" not in combined.lower()
        assert "studio.brightbean.xyz" not in combined.lower()

    def test_unknown_account_email_has_no_brightbean_branding(self, client, settings):
        settings.APP_URL = "https://pp-preview.studio.doublebr.me"

        response = client.post(
            reverse("account_reset_password"),
            {"email": "missing@example.com"},
            REMOTE_ADDR="10.99.0.2",
        )

        assert response.status_code == 302
        assert len(mail.outbox) == 1
        msg = mail.outbox[0]
        combined = f"{msg.subject}\n{msg.body}"
        assert "Hello from PunchyPea!" in msg.body
        assert "Thank you for using PunchyPea!" in msg.body
        assert "https://pp-preview.studio.doublebr.me" in msg.body
        assert "brightbean" not in combined.lower()
        assert "studio.brightbean.xyz" not in combined.lower()
