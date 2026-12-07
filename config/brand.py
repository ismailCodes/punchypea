"""Centralized brand, attribution, and source-link configuration.

Change the placeholder defaults below (or override via ``APP_*`` environment
variables) to rebrand the entire application, email templates, API docs, MCP
server metadata, and AGPL-3.0 Section 13 source link from one place.
"""

from __future__ import annotations

import environ

_env = environ.Env()

BRAND_NAME: str = _env("APP_BRAND_NAME", default="PunchyPea")
BRAND_SHORT_NAME: str = _env("APP_BRAND_SHORT_NAME", default=BRAND_NAME)
BRAND_MONOGRAM: str = (BRAND_SHORT_NAME[:1] or "P").upper()
BRAND_SLUG: str = _env("APP_BRAND_SLUG", default="punchypea")
BRAND_TAGLINE: str = _env(
    "APP_BRAND_TAGLINE",
    default="Open-source social media scheduling, approvals, and inbox studio.",
)

# Public source code URL shown in the AGPL-3.0 Section 13 footer and docs.
BRAND_SOURCE_URL: str = _env(
    "APP_SOURCE_URL",
    default="https://github.com/ismailCodes/punchypea",
)
BRAND_LICENSE_NAME: str = "GNU AGPL-3.0"

BRAND_SUPPORT_EMAIL: str = _env("APP_SUPPORT_EMAIL", default="support@punchypea.example")
BRAND_SECURITY_EMAIL: str = _env("APP_SECURITY_EMAIL", default="security@punchypea.example")

# Optional hosted policy / review links. Empty by default for self-hosted deployments.
BRAND_TERMS_URL: str = _env("APP_TERMS_URL", default="").strip()
BRAND_PRIVACY_URL: str = _env("APP_PRIVACY_URL", default="").strip()
BRAND_REVIEW_URL: str = _env("APP_REVIEW_URL", default="").strip()

# External protocol identifiers (kept centralized alongside the brand)
BRAND_MCP_SERVER_NAME: str = _env("APP_MCP_SERVER_NAME", default=BRAND_SLUG)
BRAND_USER_AGENT_BASE: str = BRAND_NAME


def get_brand_dict() -> dict[str, str]:
    """Return a template-safe dictionary of centralized brand properties."""
    return {
        "name": BRAND_NAME,
        "short_name": BRAND_SHORT_NAME,
        "monogram": BRAND_MONOGRAM,
        "slug": BRAND_SLUG,
        "tagline": BRAND_TAGLINE,
        "source_url": BRAND_SOURCE_URL,
        "license_name": BRAND_LICENSE_NAME,
        "support_email": BRAND_SUPPORT_EMAIL,
        "security_email": BRAND_SECURITY_EMAIL,
        "terms_url": BRAND_TERMS_URL,
        "privacy_url": BRAND_PRIVACY_URL,
        "review_url": BRAND_REVIEW_URL,
    }
