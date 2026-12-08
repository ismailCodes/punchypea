"""FilmGrab provider adapter — open-browse film stills via WordPress REST JSON API."""

from __future__ import annotations

import html
import re
from urllib.parse import quote_plus

import httpx

from .base import ShotProvider, ShotSearchResponse, ShotSearchResult

FILMGRAB_API_URL = "https://film-grab.com/wp-json/wp/v2/posts"

_IMG_RE = re.compile(r'src="(https://film-grab\.com/wp-content/uploads/[^"]+)"', re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")


def _extract_meta_field(content_html: str, label: str) -> str:
    pattern = re.compile(rf"{re.escape(label)}\s*:\s*(.*?)(?:</p>|<br)", re.IGNORECASE | re.DOTALL)
    m = pattern.search(content_html)
    if not m:
        return ""
    cleaned = _TAG_RE.sub("", m.group(1))
    return " ".join(html.unescape(cleaned).split()).strip()


def _to_fullres_url(thumb_url: str) -> str:
    # Strip WordPress photo-gallery /thumb/ segment and cache-buster query when matching known gallery path.
    clean = thumb_url.split("?", 1)[0]
    if "/photo-gallery/thumb/" in clean:
        return clean.replace("/photo-gallery/thumb/", "/photo-gallery/", 1)
    return clean


class FilmGrabProvider(ShotProvider):
    slug = "filmgrab"
    name = "FilmGrab"
    description = "Free, zero-account curated movie frame archive with Director and Director of Photography credits."
    requires_account = False
    supports_live_api = True
    homepage_url = "https://film-grab.com/"

    def search(self, query: str, *, filters: dict[str, str] | None = None, limit: int = 16) -> ShotSearchResponse:
        q = (query or "").strip()
        if not q:
            q = "cinematography"
        external_url = f"https://film-grab.com/?s={quote_plus(q)}"
        params: dict[str, str | int] = {"search": q, "per_page": 6, "_embed": "1"}

        try:
            resp = httpx.get(
                FILMGRAB_API_URL,
                params=params,
                headers={"User-Agent": "PunchyPea-Canvas/1.0 (+https://github.com/ismailCodes/punchypea)"},
                timeout=8.0,
                follow_redirects=True,
            )
        except httpx.RequestError:
            return ShotSearchResponse(
                provider=self.slug,
                provider_name=self.name,
                query=q,
                external_search_url=external_url,
                error="Could not reach FilmGrab right now. Try the Open Cinematography Deck or paste a URL.",
            )

        if resp.status_code != 200:
            return ShotSearchResponse(
                provider=self.slug,
                provider_name=self.name,
                query=q,
                external_search_url=external_url,
                error=f"FilmGrab returned HTTP {resp.status_code}.",
            )

        try:
            posts = resp.json()
            if not isinstance(posts, list):
                raise ValueError("Expected list response")
        except (ValueError, TypeError):
            return ShotSearchResponse(
                provider=self.slug,
                provider_name=self.name,
                query=q,
                external_search_url=external_url,
                error="Unexpected response format from FilmGrab.",
            )

        results: list[ShotSearchResult] = []
        for post in posts:
            if not isinstance(post, dict):
                continue
            title = html.unescape((post.get("title") or {}).get("rendered") or "").strip()
            link = (post.get("link") or "").strip()
            content = (post.get("content") or {}).get("rendered") or ""
            director = _extract_meta_field(content, "Director")
            dp = _extract_meta_field(content, "Director of Photography")
            year = _extract_meta_field(content, "Year")
            director_dp = " · ".join(part for part in (director, f"DP: {dp}" if dp else "") if part)

            imgs = _IMG_RE.findall(content)
            # Deduplicate while preserving gallery order, take up to 3 representative frames per film.
            seen_urls: set[str] = set()
            frames: list[str] = []
            for img in imgs:
                if img not in seen_urls:
                    seen_urls.add(img)
                    frames.append(img)
                if len(frames) >= 3:
                    break

            if not frames:
                featured = (
                    ((post.get("_embedded") or {}).get("wp:featuredmedia") or [{}])[0].get("source_url") or ""
                ).strip()
                if featured:
                    frames = [featured]

            for idx, thumb in enumerate(frames, start=1):
                if len(results) >= limit:
                    break
                full_url = _to_fullres_url(thumb)
                results.append(
                    ShotSearchResult(
                        id=f"fg-{post.get('id')}-{idx}",
                        provider=self.slug,
                        title=f"{title} — Frame {idx}" if title else f"FilmGrab Frame {idx}",
                        film_source=title,
                        director_dp=director_dp,
                        year=year,
                        thumb_url=thumb,
                        image_url=full_url,
                        source_url=link,
                        attribution=f"{title} ({year})" if year else title,
                        notes=f"Dir. {director} · DP {dp}".strip(" ·"),
                    )
                )
            if len(results) >= limit:
                break

        notice = ""
        if not results:
            notice = f"No FilmGrab film titles matched '{q}'. Try a film title or director name (e.g. 'Blade Runner', 'Her', 'Deakins')."

        return ShotSearchResponse(
            provider=self.slug,
            provider_name=self.name,
            query=q,
            results=results,
            requires_account=False,
            configured=True,
            supports_live_api=True,
            external_search_url=external_url,
            notice=notice,
        )
