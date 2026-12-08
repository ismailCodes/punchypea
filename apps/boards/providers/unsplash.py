"""Unsplash provider adapter — reuses PunchyPea's UNSPLASH_ACCESS_KEY when configured."""

from __future__ import annotations

from urllib.parse import quote_plus

import httpx
from django.conf import settings

from .base import ShotProvider, ShotSearchResponse, ShotSearchResult

UNSPLASH_API_BASE = "https://api.unsplash.com"


class UnsplashShotProvider(ShotProvider):
    slug = "unsplash"
    name = "Unsplash Cinema"
    description = "Atmospheric location and lighting photography via Unsplash (uses UNSPLASH_ACCESS_KEY)."
    requires_account = False
    supports_live_api = True
    homepage_url = "https://unsplash.com/"

    def is_configured(self) -> bool:
        return bool(getattr(settings, "UNSPLASH_ACCESS_KEY", ""))

    def search(self, query: str, *, filters: dict[str, str] | None = None, limit: int = 16) -> ShotSearchResponse:
        q = (query or "").strip() or "cinematic film lighting"
        external_url = f"https://unsplash.com/s/photos/{quote_plus(q)}"
        access_key = getattr(settings, "UNSPLASH_ACCESS_KEY", "")
        if not access_key:
            return ShotSearchResponse(
                provider=self.slug,
                provider_name=self.name,
                query=q,
                configured=False,
                external_search_url=external_url,
                notice="Unsplash search requires UNSPLASH_ACCESS_KEY in your environment. You can still paste any image URL or drop a local frame into the Shot Clipper.",
            )

        try:
            resp = httpx.get(
                f"{UNSPLASH_API_BASE}/search/photos",
                params={"query": q, "page": 1, "per_page": min(limit, 24)},
                headers={
                    "Authorization": f"Client-ID {access_key}",
                    "Accept-Version": "v1",
                },
                timeout=8.0,
            )
        except httpx.RequestError:
            return ShotSearchResponse(
                provider=self.slug,
                provider_name=self.name,
                query=q,
                external_search_url=external_url,
                error="Could not reach Unsplash right now.",
            )

        if resp.status_code != 200:
            return ShotSearchResponse(
                provider=self.slug,
                provider_name=self.name,
                query=q,
                external_search_url=external_url,
                error=f"Unsplash returned HTTP {resp.status_code}.",
            )

        try:
            data = resp.json()
            photos = data.get("results", []) if isinstance(data, dict) else []
        except (ValueError, TypeError):
            photos = []

        results: list[ShotSearchResult] = []
        for p in photos[:limit]:
            if not isinstance(p, dict):
                continue
            urls = p.get("urls") or {}
            user = p.get("user") or {}
            links = p.get("links") or {}
            color = p.get("color") or ""
            alt = (p.get("alt_description") or p.get("description") or "Unsplash still").strip()
            photographer = (user.get("name") or "Unknown").strip()
            results.append(
                ShotSearchResult(
                    id=f"unsplash-{p.get('id', '')}",
                    provider=self.slug,
                    title=alt[:120],
                    film_source="Unsplash Reference",
                    director_dp=f"Photo by {photographer}",
                    thumb_url=urls.get("small") or "",
                    image_url=urls.get("regular") or urls.get("small") or "",
                    source_url=links.get("html") or external_url,
                    palette=[color.upper()] if isinstance(color, str) and color.startswith("#") else [],
                    attribution=f"Photo by {photographer} on Unsplash",
                )
            )

        return ShotSearchResponse(
            provider=self.slug,
            provider_name=self.name,
            query=q,
            results=results,
            configured=True,
            external_search_url=external_url,
        )
