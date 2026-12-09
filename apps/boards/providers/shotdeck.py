"""ShotDeck provider adapter — deep-link query builder & subscription handoff.

ShotDeck (https://shotdeck.com) protects its library behind Cloudflare and a
paid membership wall. PunchyPea never bypasses bot protection or scrapes
paywalled content; instead this adapter builds structured ShotDeck search links
with cinematography filter hints and pairs with the 1-Click Shot Clipper for
frames a licensed user captures and drops into their moodboard.
"""

from __future__ import annotations

from urllib.parse import quote_plus

from .base import ShotProvider, ShotSearchResponse, ShotSearchResult

_SHOTDECK_PRESETS = [
    {
        "id": "sd-preset-lowkey-desk",
        "title": "Low-Key Desk & Monitor Practical",
        "film_source": "ShotDeck Query Preset",
        "framing": "Medium Close-Up",
        "lighting": "Low-Key / Screen Practical",
        "lens": "35mm–50mm",
        "camera_motion": "Locked / Slow Push",
        "notes": "Motivate key light from laptop or monitor glow; keep background ambient 2–3 stops under.",
        "query": "computer screen glow dark office",
    },
    {
        "id": "sd-preset-window-silhouette",
        "title": "Overcast Window Side-Key Portrait",
        "film_source": "ShotDeck Query Preset",
        "framing": "Medium Shot",
        "lighting": "Natural Window / Soft Fill",
        "lens": "50mm",
        "camera_motion": "Static Tripod",
        "notes": "Use negative fill on shadow side for crisp contrast ratio without artificial lights.",
        "query": "window side light overcast portrait",
    },
    {
        "id": "sd-preset-car-dusk",
        "title": "Dusk Car Interior Silhouette",
        "film_source": "ShotDeck Query Preset",
        "framing": "Tight Close-Up / Through Glass",
        "lighting": "Blue Hour / Streetlamp Rim",
        "lens": "35mm Anamorphic",
        "camera_motion": "Car Mount / Handheld",
        "notes": "Shoot through windshield reflections at dusk to add depth and foreground texture.",
        "query": "car interior dusk reflection",
    },
    {
        "id": "sd-preset-macro-detail",
        "title": "Macro Insert & Practical Texture",
        "film_source": "ShotDeck Query Preset",
        "framing": "Extreme Close-Up (ECU)",
        "lighting": "Warm Tungsten Top-Backlight",
        "lens": "85mm–100mm Macro",
        "camera_motion": "Micro Slider",
        "notes": "Capture hands, notebook ink, or display pixels to bridge talking-head cuts seamlessly.",
        "query": "macro hands writing notebook",
    },
]


class ShotDeckProvider(ShotProvider):
    slug = "shotdeck"
    name = "ShotDeck"
    description = (
        "Industry-standard film frame database. Opens ShotDeck search in your browser; "
        "drop any saved frame into the Shot Clipper to save the frame and attach shoot notes."
    )
    requires_account = True
    supports_live_api = False
    homepage_url = "https://shotdeck.com/"

    def build_search_url(self, query: str, filters: dict[str, str] | None = None) -> str:
        parts = [query.strip()] if query.strip() else []
        if filters:
            for key in ("framing", "lighting", "lens", "mood"):
                val = (filters.get(key) or "").strip()
                if val:
                    parts.append(val)
        combined = " ".join(parts).strip()
        if not combined:
            return "https://shotdeck.com/browse/stills"
        return f"https://shotdeck.com/browse/stills?search={quote_plus(combined)}"

    def search(self, query: str, *, filters: dict[str, str] | None = None, limit: int = 16) -> ShotSearchResponse:
        q = (query or "").strip()
        deep_link = self.build_search_url(q, filters=filters)
        q_lower = q.lower()

        matching = [
            preset
            for preset in _SHOTDECK_PRESETS
            if not q_lower
            or q_lower in preset["title"].lower()
            or q_lower in preset["lighting"].lower()
            or q_lower in preset["framing"].lower()
            or q_lower in preset["notes"].lower()
            or q_lower in preset["query"].lower()
        ]
        if not matching:
            matching = list(_SHOTDECK_PRESETS)

        results = [
            ShotSearchResult(
                id=p["id"],
                provider=self.slug,
                title=p["title"],
                film_source=p["film_source"],
                framing=p["framing"],
                lighting=p["lighting"],
                lens=p["lens"],
                camera_motion=p["camera_motion"],
                source_url=self.build_search_url(q or p["query"], filters=filters),
                notes=p["notes"],
                attribution="ShotDeck workflow preset (requires active ShotDeck browser login for live stills)",
            )
            for p in matching[:limit]
        ]

        return ShotSearchResponse(
            provider=self.slug,
            provider_name=self.name,
            query=q,
            results=results,
            requires_account=True,
            configured=True,
            supports_live_api=False,
            external_search_url=deep_link,
            notice=(
                "ShotDeck requires an active ShotDeck account in your browser. "
                "Click 'Open in ShotDeck' to browse licensed frames, then drop any captured frame "
                "into the 1-Click Shot Clipper above to save the frame and attach shoot notes."
            ),
        )
