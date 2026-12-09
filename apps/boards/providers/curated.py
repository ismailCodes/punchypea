"""Curated Open Cinematography Deck — zero-account, offline-safe inspiration catalog.

Ensures every self-hosted deployment has rich, searchable cinematography & lighting
setups out of the box with zero external API keys or network dependencies.
"""

from __future__ import annotations

import base64
from typing import Any

from .base import ShotProvider, ShotSearchResponse, ShotSearchResult

_DEFAULT_SVG_COLORS: tuple[str, str, str, str, str] = ("#0F172A", "#1E293B", "#4F46E5", "#F59E0B", "#E2E8F0")

# Explicit background gradient & keylight accents per curated shot card (visual preview only).
_SVG_THEMES: dict[str, tuple[str, str, str, str, str]] = {
    "curated-desk-glow": ("#0B1220", "#1E293B", "#2D4C64", "#38BDF8", "#CBD5E1"),
    "curated-screen-reflection": ("#0F172A", "#1E3A5F", "#475569", "#94A3B8", "#E2E8F0"),
    "curated-macro-notebook": ("#1C140D", "#4A3219", "#8B5E34", "#D4A373", "#F6E7CB"),
    "curated-office-layers": ("#1A2228", "#334E58", "#6B5E3A", "#C89B54", "#EAE4D7"),
    "curated-kitchen-chore": ("#1E252B", "#3B4A4E", "#6B7C7E", "#A7B3B2", "#E5E7EB"),
    "curated-dusk-car": ("#0A101D", "#1E2D44", "#364F6B", "#718096", "#F6AD55"),
    "curated-neon-cyber": ("#090D16", "#1E1B4B", "#0EA5E9", "#EC4899", "#E0E7FF"),
    "curated-golden-walk": ("#2D1B12", "#6C3B22", "#B45309", "#F59E0B", "#FEF3C7"),
    "curated-whitewall-minimal": ("#1E293B", "#475569", "#94A3B8", "#CBD5E1", "#F8FAFC"),
    "curated-bts-rig": ("#111827", "#374151", "#6B7280", "#10B981", "#F3F4F6"),
}


def _svg_data_uri(
    title: str,
    framing: str,
    lighting: str,
    colors: tuple[str, str, str, str, str] | None = None,
) -> str:
    c0, c1, c2, c3, c4 = colors or _DEFAULT_SVG_COLORS
    safe_title = title.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_meta = f"{framing} · {lighting}".replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 360">
  <defs>
    <linearGradient id="bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{c0}"/>
      <stop offset="55%" stop-color="{c1}"/>
      <stop offset="100%" stop-color="{c2}"/>
    </linearGradient>
    <radialGradient id="key" cx="72%" cy="32%" r="55%">
      <stop offset="0%" stop-color="{c3}" stop-opacity="0.72"/>
      <stop offset="100%" stop-color="{c0}" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect width="640" height="360" fill="url(#bg)"/>
  <rect width="640" height="360" fill="url(#key)"/>
  <rect x="0" y="0" width="640" height="32" fill="#090D16" fill-opacity="0.78"/>
  <rect x="0" y="328" width="640" height="32" fill="#090D16" fill-opacity="0.78"/>
  <rect x="44" y="54" width="552" height="252" fill="none" stroke="{c4}" stroke-opacity="0.22" stroke-width="1.5"/>
  <line x1="228" y1="54" x2="228" y2="306" stroke="{c4}" stroke-opacity="0.14" stroke-dasharray="4 6"/>
  <line x1="412" y1="54" x2="412" y2="306" stroke="{c4}" stroke-opacity="0.14" stroke-dasharray="4 6"/>
  <line x1="44" y1="138" x2="596" y2="138" stroke="{c4}" stroke-opacity="0.14" stroke-dasharray="4 6"/>
  <line x1="44" y1="222" x2="596" y2="222" stroke="{c4}" stroke-opacity="0.14" stroke-dasharray="4 6"/>
  <text x="28" y="256" fill="{c4}" font-family="ui-sans-serif, system-ui, sans-serif" font-size="13" font-weight="600" opacity="0.88">{safe_meta}</text>
  <text x="28" y="286" fill="#FFFFFF" font-family="ui-sans-serif, system-ui, sans-serif" font-size="22" font-weight="700">{safe_title}</text>
</svg>"""
    b64 = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


_CURATED_SHOTS: list[dict[str, Any]] = [
    {
        "id": "curated-desk-glow",
        "title": "Low-Key Desk & Monitor Practical",
        "film_source": "Creator Pre-Production Archetype",
        "director_dp": "Motivated Screen Key + Negative Fill",
        "framing": "Medium Close-Up",
        "lighting": "Low-Key Practical / Cool Cyan Glow",
        "lens": "35mm f/1.8",
        "camera_motion": "Locked Tripod / Subtle Slider",
        "notes": "Kill overhead room lights; motivate face key from display + soft tube rim behind shoulder.",
    },
    {
        "id": "curated-screen-reflection",
        "title": "Symmetrical Display Reflection Frame",
        "film_source": "Creator Pre-Production Archetype",
        "director_dp": "Double-Exposure / Glass Reflection",
        "framing": "Medium Close-Up",
        "lighting": "Dark Room / Practical Monitor",
        "lens": "50mm f/2.0",
        "camera_motion": "Static",
        "notes": "Position camera at 35° against monitor glass to layer subject's expression over UI workspace.",
    },
    {
        "id": "curated-macro-notebook",
        "title": "Macro Fountain Pen & Beat Sheet Insert",
        "film_source": "Creator Pre-Production Archetype",
        "director_dp": "Warm Tungsten Top-Side Key",
        "framing": "Extreme Close-Up (ECU)",
        "lighting": "Warm Practical Lamp (3200K)",
        "lens": "85mm Macro / Tube",
        "camera_motion": "Handheld Micro-Drift",
        "notes": "Shoot at f/2.8 for shallow focal plane sliding across handwritten script beats.",
    },
    {
        "id": "curated-office-layers",
        "title": "Layered Foreground Office Establishing",
        "film_source": "Creator Pre-Production Archetype",
        "director_dp": "Depth Staging & Practical Separation",
        "framing": "Wide Establishing",
        "lighting": "Mixed Daylight Window + Warm Practical",
        "lens": "24mm f/2.8",
        "camera_motion": "Slow Lateral Dolly",
        "notes": "Place monitors or desk lamp in foreground bokeh to frame subject on rule-of-thirds intersection.",
    },
    {
        "id": "curated-kitchen-chore",
        "title": "Overhead Sink & Mundane Routine Cutaway",
        "film_source": "Creator Pre-Production Archetype",
        "director_dp": "Top-Down Natural Window Bounce",
        "framing": "High-Angle Insert",
        "lighting": "Soft Diffused Daylight + Specular Water",
        "lens": "35mm f/2.8",
        "camera_motion": "Locked Overhead",
        "notes": "Use 45° overhead angle while washing dishes to visually anchor 'boring task' ideation voiceover.",
    },
    {
        "id": "curated-dusk-car",
        "title": "Dusk Windshield Silhouette",
        "film_source": "Creator Pre-Production Archetype",
        "director_dp": "Blue Hour Ambient + Dashboard Glow",
        "framing": "Medium Close-Up (Through Glass)",
        "lighting": "Blue Hour / Practical Streetlights",
        "lens": "35mm",
        "camera_motion": "Suction Mount / Handheld",
        "notes": "Polarizer cuts half the glare while leaving passing sky reflections across the glass.",
    },
    {
        "id": "curated-neon-cyber",
        "title": "Teal & Magenta Practical Rim Portrait",
        "film_source": "Creator Pre-Production Archetype",
        "director_dp": "Dual RGB Tube Contrast",
        "framing": "Close-Up",
        "lighting": "Neon Practical / Hard Edge Rim",
        "lens": "50mm f/1.4",
        "camera_motion": "Slow Push-In",
        "notes": "Keep key 45° off-axis in cool cyan and run low-output magenta kicker behind ear.",
    },
    {
        "id": "curated-golden-walk",
        "title": "Golden Hour Backlit Walk-and-Talk",
        "film_source": "Creator Pre-Production Archetype",
        "director_dp": "Sun Rim + White Bounce Fill",
        "framing": "Medium Wide",
        "lighting": "Golden Hour Backlight",
        "lens": "24–70mm @ 35mm",
        "camera_motion": "Gimbal Lead Tracking",
        "notes": "Shoot 30 minutes before sunset with subject between lens and sun; let flare bloom highlights.",
    },
    {
        "id": "curated-whitewall-minimal",
        "title": "Minimalist Side-Wall Journal Study",
        "film_source": "Creator Pre-Production Archetype",
        "director_dp": "Architectural Negative Space",
        "framing": "Wide / Subject Off-Center",
        "lighting": "Large Softbox / Sheer Curtain",
        "lens": "50mm f/2.0",
        "camera_motion": "Static Tripod",
        "notes": "Leave 65% clean wall space for on-screen chapter titles or kinetic script callouts.",
    },
    {
        "id": "curated-bts-rig",
        "title": "Behind-the-Scenes Camera Rig Reveal",
        "film_source": "Creator Pre-Production Archetype",
        "director_dp": "Documentary Practical Light",
        "framing": "Medium Two-Shot / POV",
        "lighting": "Overhead Studio Soft + Flagged Shadow",
        "lens": "20mm f/1.8",
        "camera_motion": "Handheld B-Cam",
        "notes": "Capture wide rig angle showing key light + C-stand + flag setup before cutting to hero A-cam.",
    },
]


class CuratedCatalogProvider(ShotProvider):
    slug = "curated"
    name = "Open Cinematography Deck"
    description = "Built-in zero-account lighting, framing, and lens reference library that works completely offline."
    requires_account = False
    supports_live_api = True
    homepage_url = ""

    def search(self, query: str, *, filters: dict[str, str] | None = None, limit: int = 16) -> ShotSearchResponse:
        q = (query or "").strip().lower()
        framing_f = ((filters or {}).get("framing") or "").strip().lower()
        lighting_f = ((filters or {}).get("lighting") or "").strip().lower()

        matched: list[ShotSearchResult] = []
        for item in _CURATED_SHOTS:
            haystack = " ".join(
                [
                    item["title"],
                    item["framing"],
                    item["lighting"],
                    item["lens"],
                    item["camera_motion"],
                    item["notes"],
                ]
            ).lower()
            if q and q not in haystack:
                continue
            if framing_f and framing_f not in item["framing"].lower():
                continue
            if lighting_f and lighting_f not in item["lighting"].lower():
                continue

            svg_uri = _svg_data_uri(item["title"], item["framing"], item["lighting"], _SVG_THEMES.get(item["id"]))
            matched.append(
                ShotSearchResult(
                    id=item["id"],
                    provider=self.slug,
                    title=item["title"],
                    film_source=item["film_source"],
                    director_dp=item["director_dp"],
                    thumb_url=svg_uri,
                    image_url=svg_uri,
                    framing=item["framing"],
                    lighting=item["lighting"],
                    lens=item["lens"],
                    camera_motion=item["camera_motion"],
                    attribution="PunchyPea Open Cinematography Deck",
                    notes=item["notes"],
                )
            )
            if len(matched) >= limit:
                break

        notice = ""
        if not matched:
            notice = "No curated setups matched those keywords. Clear filters to view all cinematography archetypes."

        return ShotSearchResponse(
            provider=self.slug,
            provider_name=self.name,
            query=query.strip(),
            results=matched,
            requires_account=False,
            configured=True,
            supports_live_api=True,
            notice=notice,
        )
