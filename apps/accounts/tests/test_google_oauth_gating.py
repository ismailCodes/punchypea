"""Regression tests for gating Google OAuth login/signup CTAs on configuration."""

import copy
import json
import os
import subprocess
import sys

import pytest
from allauth.socialaccount.models import SocialApp
from django.conf import settings as django_settings
from django.contrib.sites.models import Site
from django.urls import reverse


def _configured_google_providers(settings):
    providers = copy.deepcopy(settings.SOCIALACCOUNT_PROVIDERS)
    providers["google"] = {
        "APP": {"client_id": "test-client-id", "secret": "test-client-secret"},
        "SCOPE": ["profile", "email"],
        "AUTH_PARAMS": {"access_type": "online"},
        "VERIFIED_EMAIL": True,
    }
    return providers


def _import_socialaccount_providers(**env):
    """Import config.settings.base in a fresh interpreter and return SOCIALACCOUNT_PROVIDERS."""
    script = "import json, config.settings.base as s; print(json.dumps(s.SOCIALACCOUNT_PROVIDERS))"
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=django_settings.BASE_DIR,
        env={
            **os.environ,
            "GOOGLE_AUTH_CLIENT_ID": "",
            "GOOGLE_AUTH_CLIENT_SECRET": "",
            **env,
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return json.loads(proc.stdout)


class TestGoogleProviderSettingGating:
    @pytest.mark.parametrize(
        ("client_id", "client_secret"),
        [
            ("", ""),
            ("   ", "   "),
            ("only-client-id", ""),
            ("", "only-client-secret"),
        ],
    )
    def test_google_omitted_when_credentials_incomplete(self, client_id, client_secret):
        providers = _import_socialaccount_providers(
            GOOGLE_AUTH_CLIENT_ID=client_id,
            GOOGLE_AUTH_CLIENT_SECRET=client_secret,
        )
        assert "google" not in providers

    def test_google_included_when_both_credentials_set(self):
        providers = _import_socialaccount_providers(
            GOOGLE_AUTH_CLIENT_ID="my-client-id",
            GOOGLE_AUTH_CLIENT_SECRET="my-client-secret",
        )
        assert providers["google"]["APP"] == {
            "client_id": "my-client-id",
            "secret": "my-client-secret",
        }


@pytest.mark.django_db
class TestAuthPagesGoogleOAuthGating:
    @pytest.mark.parametrize(
        ("url_name", "cta_text"),
        [
            ("account_login", "Log in with Google"),
            ("account_signup", "Continue with Google"),
        ],
    )
    def test_omits_google_oauth_when_unconfigured(self, client, url_name, cta_text):
        response = client.get(reverse(url_name))

        assert response.status_code == 200
        body = response.content.decode()
        assert cta_text not in body
        assert "/accounts/google/login/" not in body
        assert '<div class="divider-text my-6">or</div>' not in body

    @pytest.mark.parametrize(
        ("client_id", "secret"),
        [
            ("", ""),
            ("only-id", ""),
            ("", "only-secret"),
        ],
    )
    def test_omits_google_oauth_when_provider_or_db_app_incomplete(self, client, settings, client_id, secret):
        providers = copy.deepcopy(settings.SOCIALACCOUNT_PROVIDERS)
        providers["google"] = {"APP": {"client_id": client_id, "secret": secret}}
        settings.SOCIALACCOUNT_PROVIDERS = providers

        app = SocialApp.objects.create(provider="google", name="Google", client_id=client_id, secret=secret)
        app.sites.add(Site.objects.get(id=1))

        for url_name in ("account_login", "account_signup"):
            body = client.get(reverse(url_name)).content.decode()
            assert "/accounts/google/login/" not in body
            assert "with Google" not in body

    @pytest.mark.parametrize(
        ("url_name", "cta_text"),
        [
            ("account_login", "Log in with Google"),
            ("account_signup", "Continue with Google"),
        ],
    )
    def test_renders_google_oauth_when_configured(self, client, settings, url_name, cta_text):
        settings.SOCIALACCOUNT_PROVIDERS = _configured_google_providers(settings)

        response = client.get(reverse(url_name))

        assert response.status_code == 200
        body = response.content.decode()
        assert cta_text in body
        assert "/accounts/google/login/" in body
        assert '<div class="divider-text my-6">or</div>' in body
