# Visual Canvas & Shot Inspiration — Design & Architecture Plan

## 1. Overview & Motivation

Modern video creators and social media teams plan campaigns across two complementary modes before hitting **Record** or **Publish**:

1. **Spatial Pre-Production Canvas (Milanote workflow):** A calm, tactile 2D dot-grid workspace where hooks, script beats, moodboards, reference stills, manual hex color swatches, shot lists, gear checklists, audio cues, and nested sub-boards live side by side and link with visual connector arrows.
2. **Cinematography Shot Inspiration (ShotDeck & open-catalog workflow):** Rapidly searching film and photography frames by angle, lighting, framing, and mood, then clipping chosen references directly onto a moodboard with framing, lens, and camera/lighting notes to replicate on set.

PunchyPea already has a **Kanban Idea Board** and **Media Library** (`apps/composer`, `apps/media_library`), plus a multi-platform **Post Composer**. Adding a native **`apps/boards`** Visual Canvas & Shot Inspiration Studio bridges the gap between raw inspiration and scheduled social posts—without third-party SaaS lock-in.

---

## 2. UX/UI Study: Milanote Pre-Production Workflow

Inspecting live pre-production boards (including YCImaging's 4-stage creator workflow) reveals the core UX primitives that make a spatial canvas feel effortless rather than overwhelming:

### 2.1 Spatial Grammar & Chrome
- **Clean Dot-Grid Surface:** High-contrast crisp white cards (`#FFFFFF`) over a subtle dot-grid backdrop (`#F8FAFC` / `#E2E8F0` dots aligned to PunchyPea's Slate/Indigo tokens), keeping attention on reference frames and copy.
- **Minimal Top Header:** Breadcrumb navigation (`Boards / Root Board / Sub-Board`), editable board title, a persistent **Unsorted** tray pill (`N Unsorted`) for holding unplaced scraps, **Shot Inspiration** drawer toggle, **Undo**, **Snapshot Export**, and **Promote to Post** handoff.
- **Left Vertical Tool Rail:** Drag-onto-canvas or click-to-place controls for every creative primitive:
  - **Note** (freeform card, quote/callout variant, or heading label)
  - **Column** (vertical container drop-zone that auto-stacks cards cleanly and displays item counts)
  - **Checklist** (interactive to-do / gear / shot checklist with progress indicator)
  - **Shot Reference** (cinematography still + framing/lighting/lens/camera-motion metadata + set notes)
  - **Image** (visual asset linked to Media Library or URL)
  - **Link** (external reference bookmark with domain badge)
  - **Color Swatch** (manual `#RRGGBB` hex color tile with optional swatch labels and click-to-copy)
  - **Connector Arrow** (directed SVG curve between any two items with optional label)
  - **Sub-Board** (nested board tile showing icon + child count, opening with breadcrumb trail)

### 2.2 Pan, Zoom & Keyboard Ergonomics
- Pan via middle-mouse drag, Space+drag, dedicated pan toggle, or trackpad scroll; zoom from `0.4x` to `1.8x` with `Fit` and `100%` reset controls. Viewport state (`x`, `y`, `zoom`) persists per board.
- Dragging cards into or out of a **Column** automatically reflows stack order; dragging onto free canvas preserves exact `(x, y)` coordinates.
- Client-side undo stack (`Ctrl/Cmd + Z`) reverts recent position, edit, or delete mutations cleanly.

### 2.3 Built-in "YouTube Pre-Production" Template
A 1-click starter board modeled directly on proven creator pre-production boards:
1. **Concept & Hook** column (project brief + core curiosity question callout)
2. **Story & Beat Sheet** column (script outline + pacing beats)
3. **Visual Moodboard & Lighting** column (nested **Moodboard** sub-board + seeded Idea media attachments)
4. **Shot List & Gear** column (nested **Shot List** sub-board broken into *Studio / Desk Shots*, *Routine / B-Roll Shots*, and *Outdoor / On-the-Go* columns + **Gear List** checklist)
5. **B-Roll, Audio & Publishing** column (audio tempo notes + **Publishing Readiness** checklist ready for Composer handoff)

---

## 3. Confirmed Shot Inspiration Integration (Copyright & ToS Clean)

### 3.1 Confirmed Reference Platform: ShotDeck (`https://shotdeck.com`)
Verified directly from YCImaging's pre-production walkthrough (`https://youtu.be/-gG8FjAfUVE`, ~04:50): **ShotDeck** is a primary go-to database for searchable film frames across angles, lighting, and locations.

**Observed Technical & ToS Constraints:**
- ShotDeck sits behind Cloudflare protection and requires an active paid account/subscription (`Log In` / `Start free trial`) to browse and search frames.
- **Strict Compliance Policy:** PunchyPea never scrapes behind paywalls, never bypasses anti-bot challenges, and never stores external credentials in source control.
- **How `ShotDeckProvider` Works:**
  - Provides structured cinematography filter builders (Shot Size, Lighting, Time of Day, Lens/Focal Length, Camera Movement) and generates a guided deep-link (`Open ShotDeck Search`) in the user's own browser session.
  - Pairs directly with the **1-Click Shot Clipper**: the user drops a captured reference frame, picks a Media Library asset, or pastes a public image URL, and PunchyPea imports the still into the Media Library and attaches structured ShotDeck-style cinematography tags (`Film / Source`, `Director / DP`, `Framing`, `Lighting`, `Lens`, `Camera Motion`, `Notes to Replicate`).

### 3.2 Extensible Provider Registry (`apps/boards/providers/`)
All inspiration providers implement a unified interface returning normalized `ShotSearchResult` items (`title`, `film_source`, `director_dp`, `year`, `thumb_url`, `image_url`, `source_url`, `framing`, `lighting`, `lens`, `camera_motion`, `notes`, `attribution`):

| Provider Slug | Source | Account / Key Required | Purpose |
|---|---|---|---|
| `curated` | Built-in Open Cinematography Deck | None (zero-network fallback) | Instant offline-safe lighting, framing, and camera archetypes out of the box |
| `filmgrab` | FilmGrab public WP REST API (`film-grab.com/wp-json/wp/v2/posts`) | None (`robots.txt` compliant) | Live search across film stills with Director, Cinematographer (DP), Year, and frame galleries |
| `shotdeck` | ShotDeck (`shotdeck.com`) | User's own browser subscription | Guided filter query builder + deep-link launch + transparent subscription handoff to Shot Clipper |
| `unsplash` | Unsplash API (`api.unsplash.com`) | Optional `UNSPLASH_ACCESS_KEY` | Reuses PunchyPea's existing Unsplash env configuration for atmospheric stills |

### 3.3 1-Click Shot Clipper (`apps/boards/services/shot_clipper.py`)
- **Server-Side Safe Fetch:**
  - Validates pasted URLs via `apps.common.validators.is_safe_url` on initial request and every redirect hop (preventing SSRF/DNS-rebinding), extracts `og:image` / `twitter:image` tags for reference page URLs, enforces a 15 MB download ceiling (`MAX_REMOTE_IMAGE_BYTES`) and 512 KB HTML head limit (`MAX_REMOTE_HTML_BYTES`), and verifies image bytes via `apps.media_library` MIME sniffing & quota checks.
  - Supports **File Drop / Upload** and **Workspace Media Library Pick** (`media_asset_id`) for local screenshots/frames, plus graceful feedback when a pasted URL sits behind an authenticated/bot-protected domain (`401`/`403`, preserving source URL & metadata while inviting direct frame upload).
- **Structured Shoot Metadata:**
  - Saves reusable `ShotInspiration` records and optional `shot_ref` `BoardItem` cards into the workspace Media Library with normalized cinematography fields (`film_source`, `director_dp`, `framing`, `lighting`, `lens`, `camera_motion`, `notes`, `attribution`).

---

## 4. Data Model & PunchyPea Integration

### 4.1 `apps/boards` Schema
- **`Board`**: Workspace-scoped (`WorkspaceScopedManager`), optional `parent_board` self-FK for nested sub-boards, optional `idea` FK (`composer.Idea`), `title`, `description`, `template_key`, `viewport_json`, `is_archived`.
- **`BoardItem`**: Belongs to `Board`; `kind` (`note`, `column`, `checklist`, `image`, `shot_ref`, `link`, `swatch`, `subboard`), optional `parent_column` self-FK + `position`, `target_board` FK (for `subboard`), optional `media_asset` FK (`media_library.MediaAsset`), `x`, `y`, `width`, `height`, `z_index`, `color`, `is_unsorted`, `payload_json`.
- **`BoardEdge`**: Directed visual connector (`from_item` -> `to_item`) within a `Board`, storing `label`, `style` (`curved`, `solid`, `dashed`), and `color`.
- **`ShotInspiration`**: Workspace-scoped reusable shot reference record (`provider`, `external_id`, `title`, `source_url`, `image_url`, `media_asset`, `metadata_json`, `tags`).

### 4.2 Native PunchyPea Integration & RBAC
- **Idea Board ↔ Canvas Round-Trip:**
  - Any `Idea` card or Idea Reader page exposes **Open Canvas** (`boards:idea_open_canvas`), opening its linked visual board (or seeding a starter board from the idea's title, notes, and media attachments on first access).
  - Inside any Canvas, **Promote to Post** (`boards:promote_to_post`) compiles script notes, shot checklists, and attached `MediaAsset` stills into a draft `Post` + `PostMedia` + `PlatformPost` records and navigates directly to `/workspace/<workspace_id>/compose/<post_id>/`.
- **RBAC Enforcement:**
  - Read endpoints (`board_list`, `board_detail`, `shot_search`, `board_export`) are accessible to all workspace members, including `client` and `viewer` roles.
  - All mutations (creating/editing boards, cards, edges, clipping shots, promoting to Post) strictly require the `create_posts` workspace permission (`@require_permission("create_posts")`), with matching read-only UI gating.
- **Design System & CSP Compliance:**
  - Templates extend `base.html`, use `theme/static_src/src/styles.css` CSS tokens (`--primary`, `--surface-0`, `--border`, `--text-primary`), serialize initial board state safely via `json_script`, and keep all interactivity in a static CSP-safe script (`static/boards/canvas.js`) with zero inline event handlers.
