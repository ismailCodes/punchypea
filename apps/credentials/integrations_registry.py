"""Registry and resolution helpers for org-level external integrations."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from django.conf import settings


@dataclass(frozen=True)
class IntegrationFieldSpec:
    """Schema for one input field on an external integration card."""

    name: str
    label: str
    field_type: str = "password"  # "password" | "text" | "textarea" | "select"
    required: bool = True
    secret: bool = True
    placeholder: str = ""
    help_text: str = ""
    choices: tuple[tuple[str, str], ...] = ()
    default: str = ""


@dataclass(frozen=True)
class IntegrationSpec:
    """Metadata and configuration schema for an external integration provider."""

    slug: str
    name: str
    category: str
    description: str
    fields: tuple[IntegrationFieldSpec, ...]
    unlocks: tuple[str, ...]
    env_vars: dict[str, str] = field(default_factory=dict)
    docs_hint: str = ""

    @property
    def required_keys(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields if f.required)

    @property
    def secret_keys(self) -> frozenset[str]:
        return frozenset(f.name for f in self.fields if f.secret)


EXTERNAL_INTEGRATIONS: dict[str, IntegrationSpec] = {
    "youtube_data": IntegrationSpec(
        slug="youtube_data",
        name="YouTube Data API v3",
        category="Video & Trend Research",
        description="Search top-performing competitor videos, view counts, and niche trends on YouTube.",
        fields=(
            IntegrationFieldSpec(
                name="api_key",
                label="API Key",
                field_type="password",
                required=True,
                secret=True,
                placeholder="AIza...",
                help_text="Create a YouTube Data API v3 key in Google Cloud Console.",
            ),
        ),
        unlocks=("Competitor Reference Lookup", "Weekly Idea Discovery"),
        env_vars={"api_key": "YOUTUBE_DATA_API_KEY"},
    ),
    "llm": IntegrationSpec(
        slug="llm",
        name="BYOK AI Provider",
        category="AI Commentary & Synthesis",
        description="Bring your own OpenAI, Anthropic, Google Gemini, or OpenRouter key for analytics commentary, shot-angle extraction, and video pacing visual analysis.",
        fields=(
            IntegrationFieldSpec(
                name="provider",
                label="Provider",
                field_type="select",
                required=True,
                secret=False,
                choices=(
                    ("openai", "OpenAI"),
                    ("anthropic", "Anthropic"),
                    ("gemini", "Google Gemini"),
                    ("openrouter", "OpenRouter"),
                ),
                default="openai",
            ),
            IntegrationFieldSpec(
                name="api_key",
                label="API Key",
                field_type="password",
                required=True,
                secret=True,
                placeholder="sk-...",
            ),
            IntegrationFieldSpec(
                name="model",
                label="Model (optional)",
                field_type="text",
                required=False,
                secret=False,
                placeholder="gpt-4o-mini",
                help_text="Leave blank to use the provider's fast default model.",
            ),
        ),
        unlocks=(
            "AI Analytics Commentary",
            "Shot-Angle Extractor (Boards & Ideas)",
            "Video Pacing Visual Analysis",
        ),
        env_vars={
            "provider": "BYOK_LLM_PROVIDER",
            "api_key": "BYOK_LLM_API_KEY",
            "model": "BYOK_LLM_MODEL",
        },
    ),
    "tiktok_research": IntegrationSpec(
        slug="tiktok_research",
        name="TikTok Short-Form Research",
        category="Short-Form Discovery",
        description="Optional third-party short-form video lookup via TikHub or Apify for competitor reference discovery.",
        fields=(
            IntegrationFieldSpec(
                name="provider",
                label="Adapter",
                field_type="select",
                required=True,
                secret=False,
                choices=(
                    ("tikhub", "TikHub"),
                    ("apify", "Apify"),
                ),
                default="tikhub",
            ),
            IntegrationFieldSpec(
                name="api_key",
                label="API Token",
                field_type="password",
                required=True,
                secret=True,
                placeholder="Token or API key",
            ),
        ),
        unlocks=("Short-Form Competitor Lookup", "Weekly Trending Audio Radar"),
        env_vars={
            "provider": "TIKTOK_RESEARCH_PROVIDER",
            "api_key": "TIKTOK_RESEARCH_API_KEY",
        },
    ),
    "google_search_console": IntegrationSpec(
        slug="google_search_console",
        name="Google Search Console",
        category="Search & SEO",
        description="Optional search query and impression signals for Weekly Idea Discovery.",
        fields=(
            IntegrationFieldSpec(
                name="site_url",
                label="Site URL",
                field_type="text",
                required=True,
                secret=False,
                placeholder="https://example.com or sc-domain:example.com",
            ),
            IntegrationFieldSpec(
                name="credentials_json",
                label="Service Account JSON",
                field_type="textarea",
                required=True,
                secret=True,
                placeholder='{"type": "service_account", "client_email": "...", "private_key": "..."}',
            ),
        ),
        unlocks=("Search-Backed Idea Discovery",),
        env_vars={
            "site_url": "GSC_SITE_URL",
            "credentials_json": "GSC_CREDENTIALS_JSON",
        },
    ),
    "unsplash": IntegrationSpec(
        slug="unsplash",
        name="Unsplash API",
        category="Stock & Shot References",
        description="High-resolution stock photography in the Post Composer and Visual Canvas Shot Studio.",
        fields=(
            IntegrationFieldSpec(
                name="access_key",
                label="Access Key",
                field_type="password",
                required=True,
                secret=True,
                placeholder="Unsplash Access Key",
            ),
        ),
        unlocks=("Composer Stock Photos", "Visual Canvas Shot Studio"),
        env_vars={"access_key": "UNSPLASH_ACCESS_KEY"},
    ),
    "footage_indexer": IntegrationSpec(
        slug="footage_indexer",
        name="Drive Footage Visual Indexer",
        category="Media & Footage Search",
        description="Connect your self-hosted SigLIP 2 Google Drive Footage Indexer sidecar (backed by Firebase Spark Free Tier) for natural-language Drive search and import.",
        fields=(
            IntegrationFieldSpec(
                name="base_url",
                label="Indexer Sidecar URL",
                field_type="text",
                required=True,
                secret=False,
                placeholder="http://host.docker.internal:8765",
                help_text="URL where `bin/footage-index serve` is running (use http://host.docker.internal:8765 from Docker).",
            ),
            IntegrationFieldSpec(
                name="api_token",
                label="Bearer Token (optional)",
                field_type="password",
                required=False,
                secret=True,
                placeholder="Optional FOOTAGE_INDEXER_TOKEN",
            ),
        ),
        unlocks=("Drive Footage Visual Indexer", "Visual Drive Search (Media Library & MCP)"),
        env_vars={
            "base_url": "FOOTAGE_INDEXER_URL",
            "api_token": "FOOTAGE_INDEXER_TOKEN",
        },
    ),
}


def get_integration_spec(provider: str) -> IntegrationSpec | None:
    """Return the IntegrationSpec for ``provider`` if registered."""
    return EXTERNAL_INTEGRATIONS.get((provider or "").strip().lower())


def list_integration_specs() -> list[IntegrationSpec]:
    """Return all registered external integrations in display order."""
    return list(EXTERNAL_INTEGRATIONS.values())


def derive_integration_is_configured(provider: str, credentials: dict[str, Any] | None) -> bool:
    """Return True when ``credentials`` satisfies all required keys for ``provider``."""
    spec = get_integration_spec(provider)
    if spec is None:
        return False
    creds = credentials or {}
    for field_spec in spec.fields:
        value = str(creds.get(field_spec.name) or "").strip()
        if field_spec.required and not value:
            return False
        if field_spec.choices and value:
            allowed = {choice[0] for choice in field_spec.choices}
            if value not in allowed:
                return False
    return True


def mask_integration_credentials(provider: str, credentials: dict[str, Any] | None) -> dict[str, str]:
    """Return a display-safe copy of ``credentials`` with secret values masked."""
    spec = get_integration_spec(provider)
    secret_keys = spec.secret_keys if spec else frozenset({"api_key", "access_key", "credentials_json"})
    masked: dict[str, str] = {}
    for key, raw_value in (credentials or {}).items():
        value = str(raw_value or "")
        if key in secret_keys:
            masked[key] = ("****" + value[-4:]) if len(value) > 4 else "****"
        else:
            masked[key] = value
    return masked


def _env_credentials_for(provider: str) -> dict[str, str]:
    """Read optional deployment-level env/settings overrides for ``provider``."""
    spec = get_integration_spec(provider)
    if spec is None:
        return {}
    creds: dict[str, str] = {}
    for field_name, env_name in spec.env_vars.items():
        # Respect explicit settings values (including "" via override_settings/test.py)
        # and only fall back to os.environ when the setting attribute is unset.
        raw = getattr(settings, env_name, None)
        if raw is None:
            raw = os.environ.get(env_name, "")
        text = str(raw or "").strip()
        if text:
            creds[field_name] = text
    return creds


def resolve_integration_status(organization: Any, provider: str) -> dict[str, Any]:
    """Resolve configuration source and credentials for ``(organization, provider)``.

    Precedence: deployment ``.env`` / settings override → Org ``ExternalIntegration`` → unconfigured.
    """
    spec = get_integration_spec(provider)
    if spec is None:
        return {
            "configured": False,
            "source": None,
            "credentials": None,
            "integration": None,
        }

    env_creds = _env_credentials_for(provider)
    if derive_integration_is_configured(provider, env_creds):
        return {
            "configured": True,
            "source": "env",
            "credentials": env_creds,
            "integration": None,
        }

    if organization is not None:
        from apps.credentials.models import ExternalIntegration

        org_id = getattr(organization, "id", organization)
        row = ExternalIntegration.objects.filter(
            organization_id=org_id,
            provider=provider,
            is_configured=True,
        ).first()
        if row is not None:
            return {
                "configured": True,
                "source": "ui",
                "credentials": dict(row.credentials or {}),
                "integration": row,
            }

    return {
        "configured": False,
        "source": None,
        "credentials": None,
        "integration": None,
    }


def resolve_integration_credentials(organization: Any, provider: str) -> dict[str, str] | None:
    """Return resolved credentials for ``(organization, provider)`` or ``None`` if unconfigured."""
    status = resolve_integration_status(organization, provider)
    if not status["configured"]:
        return None
    return status["credentials"]
