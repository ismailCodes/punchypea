"""Live connection test helpers for org-level external integrations."""

from __future__ import annotations

import json
from typing import Any

import httpx

from apps.credentials.integrations_registry import derive_integration_is_configured

TIMEOUT_SECONDS = 10.0


def _error_detail(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])[:220]
            if isinstance(err, str):
                return err[:220]
            if data.get("message"):
                return str(data["message"])[:220]
            if data.get("errors"):
                return str(data["errors"])[:220]
    except (ValueError, TypeError):
        pass
    return f"HTTP {resp.status_code}"


def test_integration_connection(provider: str, credentials: dict[str, Any] | None) -> tuple[bool, str]:
    """Verify ``credentials`` for ``provider`` against its live endpoint or schema.

    Returns ``(ok, human_message)``. Always bounded to 10s timeouts.
    """
    creds = credentials or {}
    if not derive_integration_is_configured(provider, creds):
        return False, "Missing required fields for this integration."

    if provider == "youtube_data":
        try:
            resp = httpx.get(
                "https://www.googleapis.com/youtube/v3/search",
                params={
                    "part": "id",
                    "q": "tutorial",
                    "maxResults": 1,
                    "type": "video",
                    "key": creds["api_key"],
                },
                timeout=TIMEOUT_SECONDS,
            )
        except httpx.RequestError as exc:
            return False, f"Network error reaching YouTube Data API: {exc}"
        if resp.status_code == 200:
            return True, "Connected to YouTube Data API v3."
        return False, f"YouTube Data API rejected key: {_error_detail(resp)}"

    if provider == "unsplash":
        try:
            resp = httpx.get(
                "https://api.unsplash.com/photos",
                params={"per_page": 1},
                headers={
                    "Authorization": f"Client-ID {creds['access_key']}",
                    "Accept-Version": "v1",
                },
                timeout=TIMEOUT_SECONDS,
            )
        except httpx.RequestError as exc:
            return False, f"Network error reaching Unsplash API: {exc}"
        if resp.status_code == 200:
            return True, "Connected to Unsplash API."
        return False, f"Unsplash rejected access key: {_error_detail(resp)}"

    if provider == "llm":
        return _test_llm(creds)

    if provider == "tiktok_research":
        return _test_tiktok_research(creds)

    if provider == "google_search_console":
        return _test_gsc(creds)

    if provider == "footage_indexer":
        return _test_footage_indexer(creds)

    return False, f"Unknown provider: {provider}"


def _test_llm(creds: dict[str, Any]) -> tuple[bool, str]:
    llm_provider = str(creds.get("provider") or "openai").strip().lower()
    api_key = str(creds.get("api_key") or "").strip()

    try:
        if llm_provider == "openai":
            resp = httpx.get(
                "https://api.openai.com/v1/models",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=TIMEOUT_SECONDS,
            )
        elif llm_provider == "anthropic":
            resp = httpx.get(
                "https://api.anthropic.com/v1/models",
                headers={
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                },
                timeout=TIMEOUT_SECONDS,
            )
        elif llm_provider == "gemini":
            resp = httpx.get(
                "https://generativelanguage.googleapis.com/v1beta/models",
                params={"key": api_key},
                timeout=TIMEOUT_SECONDS,
            )
        elif llm_provider == "openrouter":
            resp = httpx.get(
                "https://openrouter.ai/api/v1/models",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=TIMEOUT_SECONDS,
            )
        else:
            return False, f"Unsupported LLM provider: {llm_provider}"
    except httpx.RequestError as exc:
        return False, f"Network error reaching {llm_provider}: {exc}"

    if resp.status_code == 200:
        return True, f"Connected to {llm_provider}."
    return False, f"{llm_provider} rejected key: {_error_detail(resp)}"


def _test_tiktok_research(creds: dict[str, Any]) -> tuple[bool, str]:
    adapter = str(creds.get("provider") or "tikhub").strip().lower()
    api_key = str(creds.get("api_key") or "").strip()
    try:
        if adapter == "apify":
            resp = httpx.get(
                "https://api.apify.com/v2/users/me",
                params={"token": api_key},
                timeout=TIMEOUT_SECONDS,
            )
        elif adapter == "tikhub":
            resp = httpx.get(
                "https://api.tikhub.io/api/v1/tikhub/user/get_user_info",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=TIMEOUT_SECONDS,
            )
        else:
            return False, f"Unsupported research provider: {adapter}"
    except httpx.RequestError as exc:
        return False, f"Network error reaching {adapter}: {exc}"

    if resp.status_code == 200:
        return True, f"Connected to {adapter}."
    return False, f"{adapter} rejected token: {_error_detail(resp)}"


def _test_gsc(creds: dict[str, Any]) -> tuple[bool, str]:
    site_url = str(creds.get("site_url") or "").strip()
    if not (site_url.startswith("https://") or site_url.startswith("http://") or site_url.startswith("sc-domain:")):
        return False, "Site URL must start with https://, http://, or sc-domain:."
    try:
        parsed = json.loads(str(creds.get("credentials_json") or ""))
    except (ValueError, TypeError):
        return False, "Service account credentials must be valid JSON."
    if not isinstance(parsed, dict):
        return False, "Service account JSON must be an object."
    missing = [k for k in ("client_email", "private_key") if not str(parsed.get(k) or "").strip()]
    if missing:
        return False, f"Service account JSON is missing: {', '.join(missing)}."
    return True, f"Valid service account JSON for {site_url}."


def _test_footage_indexer(creds: dict[str, Any]) -> tuple[bool, str]:
    base_url = str(creds.get("base_url") or "").strip().rstrip("/")
    api_token = str(creds.get("api_token") or "").strip()
    if not (base_url.startswith("http://") or base_url.startswith("https://")):
        return False, "Indexer Sidecar URL must start with http:// or https://."
    headers = {"Authorization": f"Bearer {api_token}"} if api_token else {}
    try:
        resp = httpx.get(f"{base_url}/api/status", headers=headers, timeout=TIMEOUT_SECONDS)
    except httpx.RequestError as exc:
        return False, f"Network error reaching Footage Indexer: {exc}"
    if resp.status_code == 200:
        try:
            data = resp.json()
            backend = data.get("backend", "unknown")
            clips = data.get("clip_count", 0)
            frames = data.get("frame_count", 0)
            return True, f"Connected ({backend}, {clips} clips, {frames} frames)."
        except (ValueError, TypeError):
            return True, "Connected to Footage Indexer."
    return False, f"Footage Indexer rejected request: {_error_detail(resp)}"
