"""Board templates, Idea <-> Canvas synchronization, snapshots, and Post promotion."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from django.db import transaction

from apps.boards.models import Board, BoardEdge, BoardItem
from apps.boards.providers import get_provider
from apps.composer.models import Idea, PlatformPost, Post, PostMedia
from apps.social_accounts.models import SocialAccount

from .palette import extract_color_palette, normalize_palette_entries

BOARD_TEMPLATES: dict[str, dict[str, str]] = {
    "youtube_preproduction": {
        "key": "youtube_preproduction",
        "name": "YouTube Pre-Production",
        "tagline": "Concept, Beat Sheet, Moodboard sub-board, Shot List sub-board, Gear & Publishing Readiness.",
        "badge": "Creator Favorite",
    },
    "moodboard": {
        "key": "moodboard",
        "name": "Visual Moodboard & Grade",
        "tagline": "Freeform 2D canvas with connected shot references, lighting notes, and color swatches.",
        "badge": "Cinematography",
    },
    "blank": {
        "key": "blank",
        "name": "Blank Dot-Grid Canvas",
        "tagline": "Clean spatial workspace for freeform planning, columns, checklists, and shot cards.",
        "badge": "Freeform",
    },
}


def list_board_templates() -> list[dict[str, str]]:
    return list(BOARD_TEMPLATES.values())


def _seed_moodboard_subboard(workspace, user, parent_board: Board) -> Board:
    """Populate a nested Moodboard sub-board modeled on spatial shot-reference workflows."""
    moodboard = Board.objects.create(
        workspace=workspace,
        parent_board=parent_board,
        created_by=user,
        title="Moodboard",
        description="Visual references, composition notes, and color direction for filming.",
        template_key="moodboard",
        viewport_json={"x": 0, "y": 0, "zoom": 1.0},
    )
    curated = get_provider("curated")
    shots = curated.search("", limit=3).results if curated else []

    BoardItem.objects.create(
        board=moodboard,
        kind=BoardItem.Kind.NOTE,
        title="Shots & Visual Direction",
        x=60,
        y=48,
        width=300,
        height=110,
        z_index=1,
        payload_json={
            "body": "Pin film frames, macro inserts, and lighting ratios you want to recreate on set.",
            "variant": "heading",
        },
    )

    BoardItem.objects.create(
        board=moodboard,
        kind=BoardItem.Kind.SWATCH,
        title="Location Color Palette",
        x=60,
        y=190,
        width=300,
        height=230,
        z_index=2,
        payload_json={
            "colors": normalize_palette_entries(["#213448", "#664224", "#4B745E", "#BDC0C5", "#F6E7CB"]),
            "source_label": "Primary Location Grade",
        },
    )

    shot_items: list[BoardItem] = []
    coords = [(410, 60), (770, 140), (410, 420)]
    for idx, shot in enumerate(shots):
        sx, sy = coords[idx]
        named_palette = normalize_palette_entries(shot.palette)
        item = BoardItem.objects.create(
            board=moodboard,
            kind=BoardItem.Kind.SHOT_REF,
            title=shot.title,
            x=sx,
            y=sy,
            width=310,
            height=300,
            z_index=3 + idx,
            payload_json={
                "image_url": shot.image_url,
                "provider": shot.provider,
                "source_url": shot.source_url,
                "palette": [c["hex"] for c in named_palette],
                "palette_named": named_palette,
                "meta": {
                    "film_source": shot.film_source,
                    "director_dp": shot.director_dp,
                    "framing": shot.framing,
                    "lighting": shot.lighting,
                    "lens": shot.lens,
                    "camera_motion": shot.camera_motion,
                    "notes": shot.notes,
                },
            },
        )
        shot_items.append(item)

    if len(shot_items) >= 2:
        BoardEdge.objects.create(
            board=moodboard,
            from_item=shot_items[0],
            to_item=shot_items[1],
            label="Sequence transition",
            style=BoardEdge.Style.CURVED,
            color="#4F46E5",
        )

    return moodboard


def _seed_shotlist_subboard(workspace, user, parent_board: Board) -> Board:
    """Populate a nested Shot List sub-board grouped by filming location."""
    shot_list = Board.objects.create(
        workspace=workspace,
        parent_board=parent_board,
        created_by=user,
        title="Shot List",
        description="Scene-by-scene shots, framing notes, and camera/lighting setup per location.",
        template_key="shot_list",
        viewport_json={"x": 0, "y": 0, "zoom": 1.0},
    )

    sections = [
        (
            "Studio / Desk Shots",
            [
                "Wide establishing shot at desk",
                "Close-up screen / planning details",
                "Over-the-shoulder talking head",
            ],
            "Low-key monitor practical + soft side fill; 35mm f/1.8.",
        ),
        (
            "Routine / B-Roll Shots",
            [
                "Overhead / mundane task cutaway",
                "Macro notebook / beat sheet insert",
                "Window natural light silhouette",
            ],
            "Natural daylight + negative fill; keep shutter at 180°.",
        ),
        (
            "Outdoor / On-the-Go",
            [
                "Golden-hour walking A-roll",
                "Dusk reflection / car interior",
                "Wide environmental reveal",
            ],
            "24–70mm + wireless mic; capture ambient room tone.",
        ),
    ]

    for idx, (col_title, checklist_lines, setup_note) in enumerate(sections):
        col = BoardItem.objects.create(
            board=shot_list,
            kind=BoardItem.Kind.COLUMN,
            title=col_title,
            x=60 + idx * 350,
            y=60,
            width=310,
            height=460,
            z_index=idx + 1,
        )
        BoardItem.objects.create(
            board=shot_list,
            kind=BoardItem.Kind.CHECKLIST,
            parent_column=col,
            title="Shots Required",
            position=0,
            width=286,
            height=190,
            payload_json={
                "items": [{"id": str(uuid.uuid4())[:8], "text": line, "done": False} for line in checklist_lines]
            },
        )
        BoardItem.objects.create(
            board=shot_list,
            kind=BoardItem.Kind.NOTE,
            parent_column=col,
            title="Lighting & Lens Setup",
            position=1,
            width=286,
            height=130,
            payload_json={"body": setup_note, "variant": "card"},
        )

    return shot_list


def _populate_youtube_preproduction(board: Board, user, *, idea: Idea | None = None) -> None:
    """Build the 5-column YCImaging-inspired pre-production workflow on ``board``."""
    workspace = board.workspace
    moodboard = _seed_moodboard_subboard(workspace, user, board)
    shot_list = _seed_shotlist_subboard(workspace, user, board)

    hook_text = (
        f"Core focus: {idea.title}"
        if idea
        else '"What simple curiosity question does this video answer for the viewer?"'
    )
    about_text = (
        idea.description.strip()
        if (idea and idea.description.strip())
        else "Outline the visual premise, audience takeaway, and production scope."
    )

    col_concept = BoardItem.objects.create(
        board=board,
        kind=BoardItem.Kind.COLUMN,
        title="1. Hook & Concept",
        x=60,
        y=60,
        width=300,
        height=440,
        z_index=1,
    )
    BoardItem.objects.create(
        board=board,
        kind=BoardItem.Kind.NOTE,
        parent_column=col_concept,
        title="Curiosity Hook",
        position=0,
        payload_json={"body": hook_text, "variant": "callout"},
    )
    BoardItem.objects.create(
        board=board,
        kind=BoardItem.Kind.NOTE,
        parent_column=col_concept,
        title="About the Project",
        position=1,
        payload_json={"body": about_text, "variant": "card"},
    )

    col_story = BoardItem.objects.create(
        board=board,
        kind=BoardItem.Kind.COLUMN,
        title="2. Script & Beat Sheet",
        x=400,
        y=60,
        width=300,
        height=440,
        z_index=2,
    )
    BoardItem.objects.create(
        board=board,
        kind=BoardItem.Kind.NOTE,
        parent_column=col_story,
        title="Project Script / Beats",
        position=0,
        payload_json={
            "body": "1. Hook (0:00–0:15): Open with visual contrast.\n2. Context: Why this idea matters.\n3. Walkthrough: Show step-by-step execution.\n4. Payoff & CTA.",
            "variant": "script",
        },
    )
    BoardItem.objects.create(
        board=board,
        kind=BoardItem.Kind.CHECKLIST,
        parent_column=col_story,
        title="Pre-Production Steps",
        position=1,
        payload_json={
            "items": [
                {"id": "step-1", "text": "Lock hook & beat sheet", "done": False},
                {"id": "step-2", "text": "Gather 5+ shot references", "done": False},
                {"id": "step-3", "text": "Confirm gear & locations", "done": False},
            ]
        },
    )

    col_mood = BoardItem.objects.create(
        board=board,
        kind=BoardItem.Kind.COLUMN,
        title="3. Visual Moodboard & Grade",
        x=740,
        y=60,
        width=300,
        height=440,
        z_index=3,
    )
    BoardItem.objects.create(
        board=board,
        kind=BoardItem.Kind.SUBBOARD,
        parent_column=col_mood,
        target_board=moodboard,
        title="Moodboard",
        position=0,
        payload_json={"icon": "moodboard"},
    )
    BoardItem.objects.create(
        board=board,
        kind=BoardItem.Kind.SWATCH,
        parent_column=col_mood,
        title="Target Color Grade",
        position=1,
        payload_json={
            "colors": normalize_palette_entries(["#0F172A", "#1E293B", "#4F46E5", "#F59E0B", "#E2E8F0"]),
            "source_label": "Studio Palette",
        },
    )

    # Seed any existing Idea media attachments right into Visual Moodboard & Lighting column.
    if idea is not None:
        attached_assets = [att.media_asset for att in idea.media_attachments.select_related("media_asset").all()]
        if not attached_assets and idea.media_asset is not None:
            attached_assets = [idea.media_asset]
        for idx, asset in enumerate(attached_assets):
            if not asset:
                continue
            palette = []
            if asset.file and asset.is_image:
                try:
                    with asset.file.open("rb") as fp:
                        palette = extract_color_palette(fp.read(), num_colors=5)
                except Exception:
                    palette = []
            BoardItem.objects.create(
                board=board,
                kind=BoardItem.Kind.SHOT_REF if palette else BoardItem.Kind.IMAGE,
                parent_column=col_mood,
                media_asset=asset,
                title=asset.title or asset.filename,
                position=2 + idx,
                payload_json={
                    "image_url": asset.file.url if asset.file else "",
                    "palette": [c["hex"] for c in palette],
                    "palette_named": palette,
                    "meta": {"notes": f"Seeded from Idea: {idea.title}"},
                },
            )

    col_filming = BoardItem.objects.create(
        board=board,
        kind=BoardItem.Kind.COLUMN,
        title="4. Shot List & Gear",
        x=1080,
        y=60,
        width=300,
        height=440,
        z_index=4,
    )
    BoardItem.objects.create(
        board=board,
        kind=BoardItem.Kind.SUBBOARD,
        parent_column=col_filming,
        target_board=shot_list,
        title="Shot List",
        position=0,
        payload_json={"icon": "shot_list"},
    )
    BoardItem.objects.create(
        board=board,
        kind=BoardItem.Kind.CHECKLIST,
        parent_column=col_filming,
        title="Gear List",
        position=1,
        payload_json={
            "items": [
                {"id": "gear-1", "text": "Primary Camera + Fast Prime", "done": False},
                {"id": "gear-2", "text": "24-70mm Zoom + Tripod / Slider", "done": False},
                {"id": "gear-3", "text": "Key Light + Practical Accent", "done": False},
                {"id": "gear-4", "text": "Wireless Mic + Recorder", "done": False},
            ]
        },
    )

    col_publish = BoardItem.objects.create(
        board=board,
        kind=BoardItem.Kind.COLUMN,
        title="5. B-Roll & Publishing",
        x=1420,
        y=60,
        width=300,
        height=440,
        z_index=5,
    )
    BoardItem.objects.create(
        board=board,
        kind=BoardItem.Kind.NOTE,
        parent_column=col_publish,
        title="B-Roll & Music Tempo",
        position=0,
        payload_json={
            "body": "Pick 1–2 music tracks before shooting B-roll so pacing and transitions cut cleanly on the beat.",
            "variant": "card",
        },
    )
    BoardItem.objects.create(
        board=board,
        kind=BoardItem.Kind.CHECKLIST,
        parent_column=col_publish,
        title="Publishing Readiness",
        position=1,
        payload_json={
            "items": [
                {"id": "pub-1", "text": "First 3s hook matches thumbnail", "done": False},
                {"id": "pub-2", "text": "Captions & chapters prepared", "done": False},
                {"id": "pub-3", "text": "Promote board to Composer Post", "done": False},
            ]
        },
    )

    # Connect columns sequentially with curved arrows.
    cols = [col_concept, col_story, col_mood, col_filming, col_publish]
    for src, dst in zip(cols, cols[1:], strict=False):
        BoardEdge.objects.create(
            board=board,
            from_item=src,
            to_item=dst,
            style=BoardEdge.Style.CURVED,
            color="#4F46E5",
        )


def _populate_moodboard_root(board: Board, user) -> None:
    curated = get_provider("curated")
    shots = curated.search("", limit=2).results if curated else []
    BoardItem.objects.create(
        board=board,
        kind=BoardItem.Kind.NOTE,
        title="Visual Direction",
        x=60,
        y=60,
        width=300,
        height=130,
        z_index=1,
        payload_json={
            "body": "Pin film stills from ShotDeck or FilmGrab, extract 5-color grading palettes, and link your shot flow.",
            "variant": "callout",
        },
    )
    BoardItem.objects.create(
        board=board,
        kind=BoardItem.Kind.SWATCH,
        title="Hero Color Palette",
        x=60,
        y=220,
        width=300,
        height=230,
        z_index=2,
        payload_json={
            "colors": normalize_palette_entries(["#0F172A", "#213448", "#4F46E5", "#F59E0B", "#E2E8F0"]),
            "source_label": "Moodboard Grade",
        },
    )
    created: list[BoardItem] = []
    for idx, shot in enumerate(shots):
        named = normalize_palette_entries(shot.palette)
        item = BoardItem.objects.create(
            board=board,
            kind=BoardItem.Kind.SHOT_REF,
            title=shot.title,
            x=410 + idx * 350,
            y=70 + idx * 40,
            width=310,
            height=300,
            z_index=3 + idx,
            payload_json={
                "image_url": shot.image_url,
                "provider": shot.provider,
                "source_url": shot.source_url,
                "palette": [c["hex"] for c in named],
                "palette_named": named,
                "meta": {
                    "film_source": shot.film_source,
                    "director_dp": shot.director_dp,
                    "framing": shot.framing,
                    "lighting": shot.lighting,
                    "lens": shot.lens,
                    "camera_motion": shot.camera_motion,
                    "notes": shot.notes,
                },
            },
        )
        created.append(item)
    if len(created) >= 2:
        BoardEdge.objects.create(
            board=board,
            from_item=created[0],
            to_item=created[1],
            label="Reference cut",
            style=BoardEdge.Style.CURVED,
            color="#4F46E5",
        )


@transaction.atomic
def create_board_from_template(
    *,
    workspace,
    user,
    template_key: str = "youtube_preproduction",
    title: str = "",
    parent_board: Board | None = None,
    idea: Idea | None = None,
) -> Board:
    """Create a Board and optionally populate it from a curated workflow template."""
    key = template_key if template_key in BOARD_TEMPLATES else "blank"
    default_title = BOARD_TEMPLATES[key]["name"] if key != "blank" else "Untitled Canvas"
    board = Board.objects.create(
        workspace=workspace,
        parent_board=parent_board,
        idea=idea,
        created_by=user,
        title=(title or (idea.title if idea else default_title))[:255],
        description=BOARD_TEMPLATES[key]["tagline"] if key != "blank" else "",
        template_key=key,
        viewport_json={"x": 0, "y": 0, "zoom": 1.0},
    )

    if key == "youtube_preproduction":
        _populate_youtube_preproduction(board, user, idea=idea)
    elif key == "moodboard":
        _populate_moodboard_root(board, user)

    return board


def seed_board_from_idea(*, workspace, user, idea: Idea) -> tuple[Board, bool]:
    """Return the Idea's active pre-production board, creating & seeding one if absent."""
    existing = (
        Board.objects.for_workspace(workspace.id)
        .filter(idea=idea, parent_board__isnull=True, is_archived=False)
        .order_by("-updated_at")
        .first()
    )
    if existing:
        return existing, False
    board = create_board_from_template(
        workspace=workspace,
        user=user,
        template_key="youtube_preproduction",
        title=idea.title,
        idea=idea,
    )
    return board, True


def export_board_snapshot(board: Board) -> dict[str, Any]:
    """Produce a portable JSON snapshot of a board, its items, edges, and sub-board pointers."""
    items = list(
        board.items.select_related("media_asset", "target_board").order_by("position", "z_index", "created_at")
    )
    edges = list(board.edges.all().order_by("created_at"))
    return {
        "schema_version": 1,
        "board": {
            "id": str(board.id),
            "title": board.title,
            "description": board.description,
            "template_key": board.template_key,
            "viewport": board.viewport_json or {"x": 0, "y": 0, "zoom": 1.0},
            "parent_board_id": str(board.parent_board_id) if board.parent_board_id else None,
            "idea_id": str(board.idea_id) if board.idea_id else None,
        },
        "items": [
            {
                "id": str(item.id),
                "kind": item.kind,
                "title": item.title,
                "parent_column_id": str(item.parent_column_id) if item.parent_column_id else None,
                "target_board_id": str(item.target_board_id) if item.target_board_id else None,
                "media_asset_id": str(item.media_asset_id) if item.media_asset_id else None,
                "position": item.position,
                "x": item.x,
                "y": item.y,
                "width": item.width,
                "height": item.height,
                "z_index": item.z_index,
                "color": item.color,
                "is_unsorted": item.is_unsorted,
                "payload": item.payload_json or {},
            }
            for item in items
        ],
        "edges": [
            {
                "id": str(edge.id),
                "from_item_id": str(edge.from_item_id),
                "to_item_id": str(edge.to_item_id),
                "label": edge.label,
                "style": edge.style,
                "color": edge.color,
            }
            for edge in edges
        ],
    }


@transaction.atomic
def promote_board_to_post(
    *,
    board: Board,
    user,
    social_accounts: Iterable[SocialAccount] | None = None,
) -> Post:
    """Compile notes, shot checklist items, and media assets from a Board into a draft Post."""
    workspace = board.workspace
    items = list(
        board.items.filter(is_unsorted=False)
        .select_related("media_asset")
        .order_by("position", "z_index", "created_at")
    )

    caption_sections: list[str] = []
    notes_sections: list[str] = []
    ordered_asset_ids: list[str] = []
    seen_asset_ids: set[str] = set()

    for item in items:
        payload = item.payload_json or {}
        if item.kind == BoardItem.Kind.NOTE:
            body = str(payload.get("body") or "").strip()
            variant = str(payload.get("variant") or "card")
            if body:
                if variant == "script":
                    caption_sections.insert(0, body)
                elif variant in ("callout", "card"):
                    caption_sections.append(f"{item.title}: {body}" if item.title else body)
        elif item.kind == BoardItem.Kind.CHECKLIST:
            cl_items = payload.get("items") or []
            lines = [
                f"- {'[x]' if c.get('done') else '[ ]'} {c.get('text', '')}".strip() for c in cl_items if c.get("text")
            ]
            if lines:
                header = item.title or "Checklist"
                notes_sections.append(f"{header}:\n" + "\n".join(lines))
        elif item.kind == BoardItem.Kind.SHOT_REF:
            meta = payload.get("meta") or {}
            shot_notes = str(meta.get("notes") or "").strip()
            if shot_notes:
                notes_sections.append(f"Shot ({item.title}): {shot_notes}")

        if item.media_asset_id:
            aid = str(item.media_asset_id)
            if aid not in seen_asset_ids:
                seen_asset_ids.add(aid)
                ordered_asset_ids.append(aid)

    # Also gather MediaAssets attached inside direct child sub-boards (e.g. Moodboard) if none on root.
    if not ordered_asset_ids:
        child_items = (
            BoardItem.objects.filter(board__parent_board=board, is_unsorted=False, media_asset__isnull=False)
            .select_related("media_asset")
            .order_by("z_index", "created_at")
        )
        for child_item in child_items:
            aid = str(child_item.media_asset_id)
            if aid not in seen_asset_ids:
                seen_asset_ids.add(aid)
                ordered_asset_ids.append(aid)

    tags: list[str] = []
    if board.idea and isinstance(board.idea.tags, list):
        tags = [t.strip() for t in board.idea.tags if isinstance(t, str) and t.strip()]

    caption_text = "\n\n".join(caption_sections).strip()
    internal_notes = "\n\n".join(notes_sections).strip()

    post = Post.objects.create(
        workspace=workspace,
        author=user,
        title=board.title[:255],
        caption=caption_text,
        internal_notes=internal_notes,
        tags=tags,
    )

    if ordered_asset_ids:
        PostMedia.objects.bulk_create(
            [PostMedia(post=post, media_asset_id=aid, position=idx) for idx, aid in enumerate(ordered_asset_ids)]
        )

    if social_accounts is None:
        target_accounts = list(
            SocialAccount.objects.for_workspace(workspace.id)
            .filter(connection_status=SocialAccount.ConnectionStatus.CONNECTED)
            .order_by("platform", "account_name", "id")
        )
    else:
        target_accounts = list(social_accounts)
    if target_accounts:
        PlatformPost.objects.bulk_create([PlatformPost(post=post, social_account=acc) for acc in target_accounts])

    if board.idea and not board.idea.post_id:
        board.idea.post = post
        board.idea.save(update_fields=["post", "updated_at"])

    return post
