"""HTTP adapters for external research and BYOK LLM providers."""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any

import httpx
from django.utils.dateparse import parse_datetime

HTTP_TIMEOUT_SECONDS = 10.0
LLM_TIMEOUT_SECONDS = 15.0


class IntegrationAdapterError(Exception):
    """Raised when an external provider returns an error or times out."""


class IntegrationNotConfiguredError(IntegrationAdapterError):
    """Raised when no required provider credentials are configured for an org."""


def _parse_iso_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    return parse_datetime(str(value).strip())


def _parse_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _api_error_message(resp: httpx.Response, provider_name: str) -> str:
    try:
        payload = resp.json()
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict) and err.get("message"):
                return f"{provider_name}: {str(err['message'])[:220]}"
            if isinstance(err, str):
                return f"{provider_name}: {err[:220]}"
            if payload.get("message"):
                return f"{provider_name}: {str(payload['message'])[:220]}"
    except (ValueError, TypeError):
        pass
    return f"{provider_name} returned HTTP {resp.status_code}"


def search_youtube_videos(
    api_key: str,
    query: str,
    *,
    max_results: int = 8,
    order: str = "viewCount",
    published_after: str | None = None,
) -> list[dict[str, Any]]:
    """Search YouTube Data API v3 and enrich results with video view statistics."""
    q = " ".join((query or "").split())
    if not q:
        return []

    params: dict[str, Any] = {
        "part": "snippet",
        "type": "video",
        "q": q,
        "maxResults": max(1, min(int(max_results), 15)),
        "order": order,
        "key": api_key,
    }
    if published_after:
        params["publishedAfter"] = published_after

    try:
        search_resp = httpx.get(
            "https://www.googleapis.com/youtube/v3/search",
            params=params,
            timeout=HTTP_TIMEOUT_SECONDS,
        )
    except httpx.RequestError as exc:
        raise IntegrationAdapterError(f"YouTube search request failed: {exc}") from exc

    if search_resp.status_code != 200:
        raise IntegrationAdapterError(_api_error_message(search_resp, "YouTube Data API"))

    try:
        search_data = search_resp.json()
        raw_items = search_data.get("items") or []
    except (ValueError, TypeError, AttributeError) as exc:
        raise IntegrationAdapterError("Unexpected JSON response from YouTube search.") from exc

    video_ids: list[str] = []
    snippet_by_id: dict[str, dict[str, Any]] = {}
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        vid = (item.get("id") or {}).get("videoId")
        if not isinstance(vid, str) or not vid.strip():
            continue
        vid = vid.strip()
        if vid not in snippet_by_id:
            video_ids.append(vid)
            snippet_by_id[vid] = item.get("snippet") or {}

    if not video_ids:
        return []

    stats_by_id: dict[str, dict[str, Any]] = {}
    try:
        videos_resp = httpx.get(
            "https://www.googleapis.com/youtube/v3/videos",
            params={
                "part": "snippet,statistics",
                "id": ",".join(video_ids),
                "key": api_key,
            },
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if videos_resp.status_code == 200:
            v_data = videos_resp.json()
            for v_item in v_data.get("items") or []:
                if isinstance(v_item, dict) and v_item.get("id"):
                    stats_by_id[str(v_item["id"])] = v_item
    except (httpx.RequestError, ValueError, TypeError):
        # Fall back to snippet-only metadata if stats lookup transiently fails.
        stats_by_id = {}

    results: list[dict[str, Any]] = []
    for vid in video_ids:
        detail = stats_by_id.get(vid, {})
        snippet = detail.get("snippet") or snippet_by_id.get(vid) or {}
        statistics = detail.get("statistics") or {}
        thumbs = snippet.get("thumbnails") or {}
        thumb_url = (
            (thumbs.get("high") or {}).get("url")
            or (thumbs.get("medium") or {}).get("url")
            or (thumbs.get("default") or {}).get("url")
            or ""
        )
        title = html.unescape(str(snippet.get("title") or "")).strip()[:255]
        if not title:
            continue
        results.append(
            {
                "title": title,
                "url": f"https://www.youtube.com/watch?v={vid}",
                "platform": "youtube",
                "channel_name": html.unescape(str(snippet.get("channelTitle") or "")).strip()[:255],
                "view_count": _parse_int(statistics.get("viewCount")),
                "thumbnail_url": str(thumb_url)[:500],
                "published_at": _parse_iso_datetime(snippet.get("publishedAt")),
            }
        )

    results.sort(key=lambda r: (r["view_count"] is None, -(r["view_count"] or 0)))
    return results


def search_tiktok_research(
    adapter: str,
    api_key: str,
    query: str,
    *,
    max_results: int = 8,
) -> list[dict[str, Any]]:
    """Search short-form competitor videos using TikHub or Apify."""
    q = " ".join((query or "").split())
    if not q:
        return []

    adapter_key = (adapter or "tikhub").strip().lower()
    limit = max(1, min(int(max_results), 15))

    try:
        if adapter_key == "apify":
            resp = httpx.post(
                "https://api.apify.com/v2/acts/clockworks~free-tiktok-scraper/run-sync-get-dataset-items",
                params={"token": api_key},
                json={"searchQueries": [q], "resultsPerPage": limit},
                timeout=HTTP_TIMEOUT_SECONDS,
            )
        elif adapter_key == "tikhub":
            resp = httpx.get(
                "https://api.tikhub.io/api/v1/tiktok/web/fetch_search_video",
                params={"keyword": q, "count": limit},
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=HTTP_TIMEOUT_SECONDS,
            )
        else:
            raise IntegrationAdapterError(f"Unsupported TikTok research adapter: {adapter_key}")
    except httpx.RequestError as exc:
        raise IntegrationAdapterError(f"{adapter_key} request failed: {exc}") from exc

    if resp.status_code != 200:
        raise IntegrationAdapterError(_api_error_message(resp, adapter_key))

    try:
        payload = resp.json()
    except (ValueError, TypeError) as exc:
        raise IntegrationAdapterError(f"Unexpected JSON from {adapter_key}.") from exc

    raw_items: list[dict[str, Any]] = []
    if isinstance(payload, list):
        raw_items = [x for x in payload if isinstance(x, dict)]
    elif isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, dict):
            raw_items = [x for x in (data.get("item_list") or data.get("aweme_list") or []) if isinstance(x, dict)]
        elif isinstance(data, list):
            raw_items = [x for x in data if isinstance(x, dict)]

    results: list[dict[str, Any]] = []
    for item in raw_items[:limit]:
        url = str(item.get("webVideoUrl") or item.get("share_url") or item.get("url") or "").strip()
        if not url:
            continue
        author_meta = item.get("authorMeta") or item.get("author") or {}
        channel_name = str(
            author_meta.get("nickName") or author_meta.get("nickname") or author_meta.get("name") or ""
        ).strip()[:255]
        stats = item.get("stats") or item.get("statistics") or {}
        views = _parse_int(item.get("playCount") or stats.get("playCount") or stats.get("play_count"))
        title = str(item.get("text") or item.get("desc") or item.get("title") or url).strip()[:255]
        thumb = str(
            (item.get("videoMeta") or {}).get("coverUrl")
            or (item.get("video") or {}).get("cover")
            or item.get("cover_url")
            or ""
        ).strip()[:500]
        results.append(
            {
                "title": title,
                "url": url[:500],
                "platform": "tiktok",
                "channel_name": channel_name,
                "view_count": views,
                "thumbnail_url": thumb,
                "published_at": _parse_iso_datetime(item.get("createTimeISO")),
            }
        )
    return results


def search_tiktok_trending_audio_candidates(
    adapter: str,
    api_key: str,
    query: str,
    *,
    region: str = "US",
    count: int = 10,
) -> list[dict[str, Any]]:
    """Fetch short-form video items with music metadata for Trending Audio Radar (WF05)."""
    q = " ".join((query or "").split())
    if not q:
        return []

    adapter_key = (adapter or "tikhub").strip().lower()
    limit = max(1, min(int(count), 30))
    clean_region = (region or "US").strip().upper()[:4] or "US"

    try:
        if adapter_key == "apify":
            resp = httpx.post(
                "https://api.apify.com/v2/acts/clockworks~free-tiktok-scraper/run-sync-get-dataset-items",
                params={"token": api_key},
                json={"searchQueries": [q], "resultsPerPage": limit, "region": clean_region},
                timeout=HTTP_TIMEOUT_SECONDS,
            )
        elif adapter_key == "tikhub":
            resp = httpx.get(
                "https://api.tikhub.io/api/v1/tiktok/web/fetch_search_video",
                params={
                    "keyword": q,
                    "region": clean_region,
                    "sort_type": 1,
                    "publish_time": 7,
                    "count": limit,
                },
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=HTTP_TIMEOUT_SECONDS,
            )
        else:
            raise IntegrationAdapterError(f"Unsupported TikTok research adapter: {adapter_key}")
    except httpx.RequestError as exc:
        raise IntegrationAdapterError(f"{adapter_key} request failed: {exc}") from exc

    if resp.status_code != 200:
        raise IntegrationAdapterError(_api_error_message(resp, adapter_key))

    try:
        payload = resp.json()
    except (ValueError, TypeError) as exc:
        raise IntegrationAdapterError(f"Unexpected JSON from {adapter_key}.") from exc

    raw_items: list[dict[str, Any]] = []
    if isinstance(payload, list):
        raw_items = [x for x in payload if isinstance(x, dict)]
    elif isinstance(payload, dict):
        data = payload.get("data")
        if data is None and isinstance(payload.get("result"), dict):
            data = payload["result"].get("data")
        if isinstance(data, dict):
            candidates = (
                data.get("search_item_list")
                or data.get("item_list")
                or data.get("aweme_list")
                or data.get("data")
                or []
            )
            raw_items = [x for x in candidates if isinstance(x, dict)]
        elif isinstance(data, list):
            raw_items = [x for x in data if isinstance(x, dict)]

    normalized: list[dict[str, Any]] = []
    for item in raw_items[:limit]:
        aw = item.get("aweme_info", item) if isinstance(item.get("aweme_info"), dict) else item
        music_info = aw.get("music") or aw.get("added_sound_music_info") or aw.get("musicMeta") or {}
        if not isinstance(music_info, dict):
            music_info = {}
        author_obj = aw.get("author") or aw.get("authorMeta") or {}
        if not isinstance(author_obj, dict):
            author_obj = {}
        stats_obj = aw.get("statistics") or aw.get("stats") or {}
        if not isinstance(stats_obj, dict):
            stats_obj = {}

        video_author = str(
            author_obj.get("nickname") or author_obj.get("nickName") or author_obj.get("unique_id") or ""
        ).strip()
        title = str(music_info.get("title") or music_info.get("musicName") or "").strip()
        artist = str(
            music_info.get("author") or music_info.get("musicAuthor") or music_info.get("owner_nickname") or ""
        ).strip()
        likes = _parse_int(stats_obj.get("digg_count") or stats_obj.get("diggCount") or aw.get("diggCount")) or 0
        normalized.append(
            {
                "title": title,
                "artist": artist,
                "video_author": video_author,
                "music_info": music_info,
                "likes": max(0, likes),
            }
        )
    return normalized


DEFAULT_LLM_MODELS: dict[str, str] = {
    "openai": "gpt-4o-mini",
    "anthropic": "claude-3-5-haiku-latest",
    "gemini": "gemini-2.0-flash",
    "openrouter": "openai/gpt-4o-mini",
}


def generate_byok_llm_commentary(creds: dict[str, Any], prompt: str) -> str:
    """Call the organization's configured BYOK LLM provider for concise digest commentary."""
    provider = str(creds.get("provider") or "openai").strip().lower()
    api_key = str(creds.get("api_key") or "").strip()
    model = str(creds.get("model") or "").strip() or DEFAULT_LLM_MODELS.get(provider, "gpt-4o-mini")
    if not api_key:
        raise IntegrationNotConfiguredError("Missing LLM API key.")

    system_msg = (
        "You are a concise social media analytics editor. Summarize key shifts, top/bottom winners, "
        "and 1-2 practical next actions in plain text under 120 words based strictly on the metrics provided."
    )

    try:
        if provider in ("openai", "openrouter"):
            base_url = (
                "https://openrouter.ai/api/v1/chat/completions"
                if provider == "openrouter"
                else "https://api.openai.com/v1/chat/completions"
            )
            resp = httpx.post(
                base_url,
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system_msg},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.3,
                    "max_tokens": 250,
                },
                timeout=LLM_TIMEOUT_SECONDS,
            )
            if resp.status_code != 200:
                raise IntegrationAdapterError(_api_error_message(resp, provider))
            data = resp.json()
            return str(data["choices"][0]["message"]["content"]).strip()

        if provider == "anthropic":
            resp = httpx.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                },
                json={
                    "model": model,
                    "max_tokens": 250,
                    "system": system_msg,
                    "messages": [{"role": "user", "content": prompt}],
                },
                timeout=LLM_TIMEOUT_SECONDS,
            )
            if resp.status_code != 200:
                raise IntegrationAdapterError(_api_error_message(resp, "anthropic"))
            data = resp.json()
            blocks = data.get("content") or []
            return "\n".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict)).strip()

        if provider == "gemini":
            resp = httpx.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                params={"key": api_key},
                json={
                    "contents": [{"parts": [{"text": f"{system_msg}\n\n{prompt}"}]}],
                    "generationConfig": {"temperature": 0.3, "maxOutputTokens": 250},
                },
                timeout=LLM_TIMEOUT_SECONDS,
            )
            if resp.status_code != 200:
                raise IntegrationAdapterError(_api_error_message(resp, "gemini"))
            data = resp.json()
            parts = data["candidates"][0]["content"]["parts"]
            return "\n".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()

        raise IntegrationAdapterError(f"Unsupported LLM provider: {provider}")
    except httpx.RequestError as exc:
        raise IntegrationAdapterError(f"{provider} request failed: {exc}") from exc
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise IntegrationAdapterError(f"Unexpected response format from {provider}.") from exc
