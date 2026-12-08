"""Shot Inspiration Provider Registry."""

from __future__ import annotations

from .base import ShotProvider, ShotSearchResponse
from .curated import CuratedCatalogProvider
from .filmgrab import FilmGrabProvider
from .shotdeck import ShotDeckProvider
from .unsplash import UnsplashShotProvider

_PROVIDERS: dict[str, ShotProvider] = {
    "curated": CuratedCatalogProvider(),
    "filmgrab": FilmGrabProvider(),
    "shotdeck": ShotDeckProvider(),
    "unsplash": UnsplashShotProvider(),
}


def get_provider(slug: str) -> ShotProvider | None:
    return _PROVIDERS.get((slug or "").strip().lower())


def list_providers() -> list[dict]:
    return [provider.descriptor() for provider in _PROVIDERS.values()]


def search_provider(
    slug: str,
    query: str,
    *,
    filters: dict[str, str] | None = None,
    limit: int = 16,
) -> ShotSearchResponse:
    provider = get_provider(slug) or _PROVIDERS["curated"]
    return provider.search(query, filters=filters, limit=limit)
