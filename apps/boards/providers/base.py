"""Shot Inspiration Provider Registry & base abstractions."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field


@dataclass(slots=True)
class ShotSearchResult:
    """Normalized shot inspiration item returned by any provider."""

    id: str
    provider: str
    title: str
    film_source: str = ""
    director_dp: str = ""
    year: str = ""
    thumb_url: str = ""
    image_url: str = ""
    source_url: str = ""
    framing: str = ""
    lighting: str = ""
    lens: str = ""
    camera_motion: str = ""
    palette: list[str] = field(default_factory=list)
    attribution: str = ""
    notes: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(slots=True)
class ShotSearchResponse:
    """Normalized response returned by a shot inspiration provider search."""

    provider: str
    provider_name: str
    query: str
    results: list[ShotSearchResult] = field(default_factory=list)
    requires_account: bool = False
    configured: bool = True
    supports_live_api: bool = True
    external_search_url: str = ""
    notice: str = ""
    error: str = ""

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["results"] = [r.to_dict() for r in self.results]
        return payload


class ShotProvider(ABC):
    """Abstract base class for shot inspiration providers."""

    slug: str = ""
    name: str = ""
    description: str = ""
    requires_account: bool = False
    supports_live_api: bool = True
    homepage_url: str = ""

    def is_configured(self) -> bool:
        return True

    def descriptor(self) -> dict:
        return {
            "slug": self.slug,
            "name": self.name,
            "description": self.description,
            "requires_account": self.requires_account,
            "supports_live_api": self.supports_live_api,
            "configured": self.is_configured(),
            "homepage_url": self.homepage_url,
        }

    @abstractmethod
    def search(self, query: str, *, filters: dict[str, str] | None = None, limit: int = 16) -> ShotSearchResponse:
        """Search the provider for shot references matching query and optional cinematography filters."""
