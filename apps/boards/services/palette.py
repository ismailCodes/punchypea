"""Pillow-based 5-color grading palette extractor and perceptual color namer."""

from __future__ import annotations

import contextlib
import io
import math
from typing import Any

from django.conf import settings
from PIL import Image, ImageOps

# Curated cinematography & UI color anchors for human-friendly swatch labels.
_COLOR_ANCHORS: tuple[tuple[str, tuple[int, int, int]], ...] = (
    ("Obsidian Night", (10, 14, 23)),
    ("Charcoal Slate", (30, 41, 59)),
    ("Oxford Blue", (33, 52, 72)),
    ("Midnight Indigo", (49, 46, 129)),
    ("Electric Indigo", (79, 70, 229)),
    ("Cobalt Sky", (37, 99, 235)),
    ("Cinema Teal", (15, 118, 110)),
    ("Deep Cyan", (14, 116, 144)),
    ("Steel Mist", (100, 116, 139)),
    ("Silver Sand", (189, 192, 197)),
    ("Cloud White", (241, 245, 249)),
    ("Warm Ivory", (246, 231, 203)),
    ("Golden Amber", (217, 119, 6)),
    ("Tungsten Gold", (245, 158, 11)),
    ("Warm Sepia", (102, 66, 36)),
    ("Umber Bronze", (74, 50, 25)),
    ("Terracotta Rust", (180, 83, 9)),
    ("Crimson Velvet", (153, 27, 27)),
    ("Neon Rose", (225, 29, 72)),
    ("Magenta Neon", (219, 39, 119)),
    ("Violet Dusk", (124, 58, 237)),
    ("Amazon Moss", (75, 116, 94)),
    ("Emerald Film", (16, 185, 129)),
    ("Olive Shadow", (85, 97, 68)),
)

_MAX_IMAGE_PIXELS = getattr(settings, "MEDIA_LIBRARY_MAX_IMAGE_PIXELS", 30_000_000)


def name_hex_color(hex_code: str) -> str:
    """Return the nearest human-readable cinematography swatch label for #RRGGBB."""
    clean = (hex_code or "").strip().lstrip("#")
    if len(clean) != 6:
        return "Custom Swatch"
    try:
        r = int(clean[0:2], 16)
        g = int(clean[2:4], 16)
        b = int(clean[4:6], 16)
    except ValueError:
        return "Custom Swatch"

    best_name = "Custom Swatch"
    best_dist = float("inf")
    for label, (ar, ag, ab) in _COLOR_ANCHORS:
        dist = (r - ar) ** 2 + (g - ag) ** 2 + (b - ab) ** 2
        if dist < best_dist:
            best_dist = dist
            best_name = label
    return best_name


def _rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    r, g, b = (max(0, min(255, int(c))) for c in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


def _rgb_distance(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def extract_color_palette(source: Any, num_colors: int = 5) -> list[dict[str, str]]:
    """Extract up to ``num_colors`` dominant, visually distinct hex swatches using Pillow.

    ``source`` may be raw ``bytes``, ``bytearray``, a binary file-like object,
    or a Django ``FieldFile``. Returns ``[{"hex": "#RRGGBB", "name": "..."}]``.
    """
    if num_colors <= 0:
        return []

    stream: io.BytesIO
    if isinstance(source, bytes | bytearray):
        stream = io.BytesIO(bytes(source))
    elif hasattr(source, "read"):
        pos = None
        if hasattr(source, "tell"):
            try:
                pos = source.tell()
            except Exception:
                pos = None
        if hasattr(source, "seek"):
            with contextlib.suppress(Exception):
                source.seek(0)
        data = source.read()
        if pos is not None and hasattr(source, "seek"):
            with contextlib.suppress(Exception):
                source.seek(pos)
        stream = io.BytesIO(data)
    else:
        return []

    if stream.getbuffer().nbytes == 0:
        return []

    try:
        with Image.open(stream) as img:
            width, height = img.size
            if img.format == "JPEG":
                img.draft("RGB", (320, 320))
            elif width * height > _MAX_IMAGE_PIXELS:
                raise ValueError("Image pixel dimensions exceed safe limit")

            img = ImageOps.exif_transpose(img) or img
            if img.mode != "RGB":
                img = img.convert("RGB")
            img.thumbnail((160, 160), Image.Resampling.LANCZOS)

            quantized = img.quantize(colors=16, method=Image.Quantize.MEDIANCUT)
            palette_bytes = quantized.getpalette() or []
            counts = quantized.getcolors(maxcolors=256) or []
    except Exception:
        return []

    # Pair (pixel_count, (r, g, b)) sorted from most prevalent to least.
    clusters: list[tuple[int, tuple[int, int, int]]] = []
    for count, idx in counts:
        base = idx * 3
        if base + 2 < len(palette_bytes):
            rgb = (palette_bytes[base], palette_bytes[base + 1], palette_bytes[base + 2])
            clusters.append((count, rgb))
    clusters.sort(key=lambda item: item[0], reverse=True)

    if not clusters:
        return []

    selected: list[tuple[int, int, int]] = []
    for threshold in (38.0, 20.0, 0.0):
        for _, rgb in clusters:
            if len(selected) >= num_colors:
                break
            if all(_rgb_distance(rgb, existing) >= threshold for existing in selected):
                selected.append(rgb)
        if len(selected) >= num_colors:
            break

    # Deduplicate exact hex strings while preserving order.
    out: list[dict[str, str]] = []
    seen_hex: set[str] = set()
    for rgb in selected[:num_colors]:
        hx = _rgb_to_hex(rgb)
        if hx in seen_hex:
            continue
        seen_hex.add(hx)
        out.append({"hex": hx, "name": name_hex_color(hx)})
    return out


def normalize_palette_entries(raw_palette: Any) -> list[dict[str, str]]:
    """Normalize either ['#AABBCC'] or [{'hex': '#AABBCC', 'name': '...'}] into named swatch dicts."""
    if not isinstance(raw_palette, list):
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in raw_palette:
        hx = ""
        label = ""
        if isinstance(entry, str):
            hx = entry.strip().upper()
        elif isinstance(entry, dict):
            hx = str(entry.get("hex") or "").strip().upper()
            label = str(entry.get("name") or "").strip()
        if len(hx) == 7 and hx.startswith("#") and hx not in seen:
            seen.add(hx)
            out.append({"hex": hx, "name": label or name_hex_color(hx)})
        if len(out) >= 5:
            break
    return out
