"""1-Click Shot Clipper service: SSRF-safe URL fetch, file drop, Media Library pick & palette extraction."""

from __future__ import annotations

import contextlib
import html
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import Max

from apps.boards.models import Board, BoardItem, ShotInspiration
from apps.common.validators import is_safe_url
from apps.media_library.models import MediaAsset
from apps.media_library.quotas import StorageQuotaExceededError
from apps.media_library.services import create_asset

from .palette import extract_color_palette, normalize_palette_entries

MAX_REMOTE_IMAGE_BYTES = 15 * 1024 * 1024
MAX_REMOTE_HTML_BYTES = 512 * 1024

_OG_IMAGE_RE = re.compile(
    r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]+content=["\']([^"\']+)["\']',
    re.IGNORECASE,
)
_OG_TITLE_RE = re.compile(
    r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
    re.IGNORECASE,
)

_BROWSER_HEADERS = {
    "User-Agent": "PunchyPea-Canvas/1.0 (+https://github.com/ismailCodes/punchypea)",
    "Accept": "image/avif,image/webp,image/png,image/jpeg,text/html;q=0.8,*/*;q=0.5",
}


class ShotClipError(Exception):
    """Structured user-facing error from the Shot Clipper."""

    def __init__(self, message: str, *, status_code: int = 400, blocked_remote: bool = False):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.blocked_remote = blocked_remote


@dataclass(slots=True)
class ShotClipResult:
    inspiration: ShotInspiration
    board_item: BoardItem | None
    palette: list[dict[str, str]]
    notice: str = ""


def _safe_fetch_bytes(url: str, *, allow_html: bool = True, max_redirects: int = 4) -> tuple[bytes, str, str]:
    """Fetch a public HTTP(S) URL with per-hop SSRF validation and bounded streaming."""
    if not is_safe_url(url):
        raise ShotClipError(
            "URL must use http(s) and resolve to a public host (private/local network URLs are blocked).",
            status_code=400,
        )

    current_url = url
    with httpx.Client(follow_redirects=False, timeout=12.0, headers=_BROWSER_HEADERS) as client:
        for _ in range(max_redirects + 1):
            try:
                with client.stream("GET", current_url) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        location = resp.headers.get("Location")
                        if not location:
                            raise ShotClipError("Remote server returned an empty redirect.", status_code=400)
                        next_url = urljoin(current_url, location)
                        if not is_safe_url(next_url):
                            raise ShotClipError("Redirect target blocked by SSRF policy.", status_code=400)
                        current_url = next_url
                        continue

                    if resp.status_code in (401, 403):
                        host = urlparse(current_url).netloc or "that site"
                        raise ShotClipError(
                            f"{host} requires login or bot verification ({resp.status_code}). "
                            "Save the frame from your browser and drop the image file directly into the Shot Clipper.",
                            status_code=422,
                            blocked_remote=True,
                        )
                    if resp.status_code != 200:
                        raise ShotClipError(
                            f"Could not fetch reference URL (HTTP {resp.status_code}).",
                            status_code=502,
                        )

                    content_type = (resp.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
                    is_image = content_type.startswith("image/")
                    is_html = allow_html and content_type in ("text/html", "application/xhtml+xml", "")
                    if not is_image and not is_html:
                        raise ShotClipError(
                            f"Unsupported content type '{content_type or 'unknown'}'. Expected an image or reference page.",
                            status_code=400,
                        )

                    cap = MAX_REMOTE_IMAGE_BYTES if is_image else MAX_REMOTE_HTML_BYTES
                    declared = resp.headers.get("content-length") or ""
                    if declared.isdigit() and int(declared) > cap:
                        raise ShotClipError("Remote reference file exceeds the 15 MB limit.", status_code=400)

                    buf = bytearray()
                    for chunk in resp.iter_bytes():
                        buf += chunk
                        if len(buf) > cap:
                            raise ShotClipError(
                                "Remote reference file exceeds the maximum allowed size.", status_code=400
                            )
                    return bytes(buf), content_type, current_url
            except httpx.HTTPError as exc:
                raise ShotClipError(f"Could not fetch URL: {exc}", status_code=502) from exc

    raise ShotClipError("Too many redirects while fetching reference URL.", status_code=400)


def _guess_extension(content_type: str, url: str) -> str:
    ext_map = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
    }
    if content_type in ext_map:
        return ext_map[content_type]
    path = urlparse(url).path.lower()
    for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        if path.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext
    return ".jpg"


def _fetch_image_from_url(
    url: str,
) -> tuple[bytes, str, str, str]:
    """Return (image_bytes, mime_type, resolved_image_url, page_title)."""
    body, ctype, final_url = _safe_fetch_bytes(url, allow_html=True)
    if ctype.startswith("image/"):
        return body, ctype, final_url, ""

    # HTML page pasted (e.g. FilmGrab film page): follow og:image / twitter:image safely.
    text = body.decode("utf-8", errors="replace")
    img_match = _OG_IMAGE_RE.search(text)
    if not img_match:
        raise ShotClipError(
            "No preview image found at that page URL. Paste the direct image URL or upload a screenshot.",
            status_code=422,
        )
    og_img = urljoin(final_url, html.unescape(img_match.group(1).strip()))
    title_match = _OG_TITLE_RE.search(text)
    page_title = html.unescape(title_match.group(1).strip()) if title_match else ""
    img_bytes, img_ctype, img_final = _safe_fetch_bytes(og_img, allow_html=False)
    return img_bytes, img_ctype, img_final, page_title


def clip_shot_to_workspace(
    *,
    workspace,
    user,
    board: Board | None = None,
    title: str = "",
    provider: str = "custom",
    external_id: str = "",
    source_url: str = "",
    image_url: str = "",
    uploaded_file=None,
    media_asset_id: str = "",
    metadata: dict[str, Any] | None = None,
    preset_palette: list[Any] | None = None,
    tags: list[str] | None = None,
    x: float | None = None,
    y: float | None = None,
    parent_column_id: str = "",
    allow_metadata_only: bool = False,
) -> ShotClipResult:
    """Clip a shot still (upload, media library asset, or public URL), extract its 5-color palette,
    store a reusable ShotInspiration, and optionally place a ``shot_ref`` card onto ``board``.
    """
    meta = dict(metadata or {})
    clean_title = (title or meta.get("film_source") or "Shot Reference").strip()[:255]
    clean_provider = (provider or "custom").strip()[:40]
    clean_source_url = (source_url or "").strip()[:500]
    raw_image_url = (image_url or "").strip()
    is_data_uri = raw_image_url.startswith("data:image/svg+xml")
    clean_image_url = raw_image_url if is_data_uri else raw_image_url[:500]

    asset: MediaAsset | None = None
    image_bytes: bytes | None = None
    palette: list[dict[str, str]] = normalize_palette_entries(preset_palette)
    notice = ""

    if media_asset_id:
        asset = (
            MediaAsset.objects.for_workspace_with_shared(
                workspace_id=workspace.id,
                organization_id=workspace.organization_id,
            )
            .filter(id=media_asset_id)
            .first()
        )
        if not asset:
            raise ShotClipError("Selected Media Library asset was not found.", status_code=404)
        clean_image_url = asset.file.url if asset.file else clean_image_url
        if not title and (asset.title or asset.filename):
            clean_title = (asset.title or asset.filename)[:255]
        if asset.file:
            with contextlib.suppress(Exception), asset.file.open("rb") as fp:
                image_bytes = fp.read()

    elif uploaded_file is not None:
        try:
            asset = create_asset(
                organization=workspace.organization,
                workspace=workspace,
                uploaded_file=uploaded_file,
                uploaded_by=user,
                title=clean_title,
                alt_text=str(meta.get("notes") or "")[:300],
                tags=tags or ["shot-reference"],
            )
            asset.source = clean_provider or "shot_clipper"
            if clean_source_url:
                asset.source_url = clean_source_url
            asset.processing_status = MediaAsset.ProcessingStatus.COMPLETED
            asset.save(update_fields=["source", "source_url", "processing_status", "updated_at"])
        except StorageQuotaExceededError as exc:
            raise ShotClipError(str(exc), status_code=413) from exc
        except ValidationError as exc:
            msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            raise ShotClipError(msg, status_code=400) from exc

        clean_image_url = asset.file.url if asset.file else ""
        with contextlib.suppress(Exception), asset.file.open("rb") as fp:
            image_bytes = fp.read()

    elif clean_image_url.startswith("data:image/svg+xml"):
        # Built-in curated SVG archetypes carry their palette directly.
        if not palette:
            palette = normalize_palette_entries(["#0F172A", "#1E293B", "#4F46E5", "#F59E0B", "#E2E8F0"])

    elif clean_image_url or clean_source_url:
        fetch_target = clean_image_url or clean_source_url
        try:
            img_bytes, img_ctype, resolved_img_url, page_title = _fetch_image_from_url(fetch_target)
            image_bytes = img_bytes
            clean_image_url = resolved_img_url[:500]
            if not title and page_title:
                clean_title = page_title[:255]

            ext = _guess_extension(img_ctype, resolved_img_url)
            dl_name = f"shot-{clean_provider}{ext}"
            upload_obj = SimpleUploadedFile(dl_name, img_bytes, content_type=img_ctype)
            try:
                asset = create_asset(
                    organization=workspace.organization,
                    workspace=workspace,
                    uploaded_file=upload_obj,
                    uploaded_by=user,
                    title=clean_title,
                    alt_text=str(meta.get("notes") or "")[:300],
                    tags=tags or ["shot-reference", clean_provider],
                )
                asset.source = clean_provider
                asset.source_url = (clean_source_url or resolved_img_url)[:500]
                asset.processing_status = MediaAsset.ProcessingStatus.COMPLETED
                asset.save(update_fields=["source", "source_url", "processing_status", "updated_at"])
                clean_image_url = asset.file.url if asset.file else clean_image_url
            except (StorageQuotaExceededError, ValidationError):
                # Keep remote image URL + extracted palette even if local asset import fails/exceeds quota.
                asset = None
        except ShotClipError as exc:
            if exc.blocked_remote and allow_metadata_only:
                notice = exc.message
                clean_image_url = ""
            else:
                raise
    elif not allow_metadata_only:
        raise ShotClipError("Provide an image upload, Media Library asset, or public URL.", status_code=400)

    if image_bytes:
        extracted = extract_color_palette(image_bytes, num_colors=5)
        if extracted:
            palette = extracted

    meta_payload = {
        "film_source": str(meta.get("film_source") or "").strip(),
        "director_dp": str(meta.get("director_dp") or "").strip(),
        "framing": str(meta.get("framing") or "").strip(),
        "lighting": str(meta.get("lighting") or "").strip(),
        "lens": str(meta.get("lens") or "").strip(),
        "camera_motion": str(meta.get("camera_motion") or "").strip(),
        "notes": str(meta.get("notes") or "").strip(),
        "attribution": str(meta.get("attribution") or "").strip(),
    }
    if is_data_uri:
        meta_payload["preview_data_uri"] = raw_image_url

    inspiration = ShotInspiration.objects.create(
        workspace=workspace,
        created_by=user,
        provider=clean_provider,
        external_id=(external_id or "")[:128],
        title=clean_title,
        source_url=clean_source_url,
        image_url="" if (is_data_uri or clean_image_url.startswith("/")) else clean_image_url[:500],
        media_asset=asset,
        palette_json=palette,
        metadata_json=meta_payload,
        tags=list(tags or []),
    )

    board_item: BoardItem | None = None
    if board is not None:
        parent_col = None
        pos = 0
        if parent_column_id:
            parent_col = board.items.filter(id=parent_column_id, kind=BoardItem.Kind.COLUMN).first()
            if parent_col:
                max_pos = parent_col.column_items.aggregate(m=Max("position"))["m"]
                pos = (max_pos + 1) if max_pos is not None else 0

        max_z = board.items.aggregate(m=Max("z_index"))["m"] or 1
        card_image_url = asset.file.url if (asset and asset.file) else clean_image_url
        board_item = BoardItem.objects.create(
            board=board,
            kind=BoardItem.Kind.SHOT_REF,
            parent_column=parent_col,
            media_asset=asset,
            title=clean_title,
            position=pos,
            x=float(x if x is not None else 120.0),
            y=float(y if y is not None else 120.0),
            width=300.0,
            height=300.0,
            z_index=max_z + 1,
            payload_json={
                "inspiration_id": str(inspiration.id),
                "image_url": card_image_url,
                "provider": clean_provider,
                "source_url": clean_source_url,
                "palette": [c["hex"] for c in palette],
                "palette_named": palette,
                "meta": inspiration.metadata_json,
            },
        )

    return ShotClipResult(
        inspiration=inspiration,
        board_item=board_item,
        palette=palette,
        notice=notice,
    )
