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


def list_providers(*, organization: object | None = None) -> list[dict]:
    return [provider.descriptor(organization=organization) for provider in _PROVIDERS.values()]


def search_provider(
    slug: str,
    query: str,
    *,
    filters: dict[str, str] | None = None,
    limit: int = 16,
    organization: object | None = None,
) -> ShotSearchResponse:
    provider = get_provider(slug) or _PROVIDERS["curated"]
    if isinstance(provider, UnsplashShotProvider):
        return provider.search(query, filters=filters, limit=limit, organization=organization)
    return provider.search(query, filters=filters, limit=limit)
