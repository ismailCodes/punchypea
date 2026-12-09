# Visual Canvas & Shot Inspiration Studio

Plan shoots, visual moodboards, lighting setups, beat sheets, and shot lists on a tactile 2D spatial workspace—and clip reference frames straight onto the board with framing, lighting, lens, and set notes.

## 2D Dot-Grid Spatial Canvas

Open **Canvas** from the left sidebar (`apps/boards`) to create or open a board.

- **Pan & Zoom Ergonomics:** Hold `Space + drag` or middle-mouse drag (or toggle the **Pan** pill in the bottom viewport bar) to pan across the dot-grid stage. Zoom smoothly from `0.35x` to `1.8x` with trackpad/wheel controls, `+` / `-`, or reset cleanly (`Fit` / `100%`). Each board persists its viewport coordinates (`viewport_json`).
- **Undo History:** Client-side `Ctrl/Cmd + Z` undo reverts recent card moves, edits, and deletions without losing flow.
- **Unsorted Tray:** Park unplaced rough notes, links, or frames in the persistent **Unsorted** tray (`N Unsorted`) in the top toolbar until you decide where they belong on the grid.
- **Portable JSON Snapshots:** Click **Snapshot** (`boards:board_snapshot`) in the top bar to inspect or download (`?download=1`) a portable JSON export of the entire board graph.

<div class="pp-shot-grid">

![Visual Canvas board showing columns, checklists, nested sub-board portal, SVG connectors, and clipped shot cards with framing, lighting, and lens tags](/images/desktop/canvas-board.png)

![Visual Canvas responsive mobile touch viewport with left tool rail and pan/zoom controls](/images/mobile/canvas-board-mobile.png)

</div>

## 8 Card Primitives & SVG Connectors

Drag from or click any tool in the left vertical rail to place spatial cards (`BoardItem.Kind`):

| Kind | Slug | Purpose & Capabilities |
|---|---|---|
| **Note** | `note` | Freeform markdown card, quote callout, script/beat sheet, or dark section heading (`variant`). |
| **Column** | `column` | Auto-stacking vertical container drop-zone that displays live child item counts and reflows cards cleanly when dragged in or out. |
| **Checklist** | `checklist` | Interactive gear, shot, or publishing readiness checklist with completion counts. |
| **Shot Reference** | `shot_ref` | Cinematography still saved into your workspace Media Library alongside framing, lighting, lens, and camera-motion tags, film/DP credit, and set replication notes. |
| **Image** | `image` | Still image linked from the workspace Media Library or directly uploaded. |
| **Link** | `link` | External reference bookmark card with domain metadata. |
| **Color Swatch** | `swatch` | Manual `#RRGGBB` hex color tiles with optional labels and one-click hex copy for set and lighting references. |
| **Sub-Board** | `subboard` | Nested board portal (`12`-level maximum nesting depth with cycle checks and breadcrumb navigation). |

### Directed SVG Connector Arrows (`BoardEdge`)
Select **Arrow** in the left rail to draw directed SVG curves linking any two cards or columns—ideal for mapping a visual hook to a lighting setup, shot sequence, or publishing deliverable. Connectors support `curved`, `solid` (straight), and `dashed` styles, optional labels, and custom hex colors.

## Built-In Starter Templates

When creating a new board (`templates_catalog.py`), choose from three templates:

1. **`youtube_preproduction` (YouTube Pre-Production):** 5 columns (*Hook & Concept*, *Script & Beat Sheet*, *Visual Moodboard & Lighting*, *Shot List & Gear*, *B-Roll & Publishing*), script/beat callouts, **Pre-Production Steps**, **Gear List**, and **Publishing Readiness** checklists, plus two pre-wired nested sub-boards (**Moodboard** and **Shot List**).
2. **`moodboard` (Visual Moodboard & Lighting):** Freeform 2D spatial canvas pre-seeded with connected cinematography reference stills, framing/lens tags, and lighting notes.
3. **`blank` (Blank Dot-Grid Canvas):** Clean open canvas ready for custom layouts.

## Shot Inspiration Drawer (4 Providers)

Click **Shot Inspiration** in the top canvas toolbar to open the slide-over research and clipping drawer (`apps/boards/providers/`).

![Visual Canvas with the Shot Inspiration & Clipper drawer open showing 1-Click Shot Clipper and Open Cinematography Deck results](/images/desktop/canvas-shot-drawer.png)

PunchyPea ships a modular provider registry with **four adapters** returning normalized cinematography metadata (`title`, `film_source`, `director_dp`, `year`, `framing`, `lighting`, `lens`, `camera_motion`, `notes`, `attribution`):

| Provider Slug | Source | Credentials | Behavior & Compliance |
|---|---|---|---|
| `curated` | **Open Cinematography Deck** | None (built-in) | Offline-safe lighting, framing, and camera archetypes ready immediately with zero external requests. |
| `filmgrab` | **FilmGrab** | None | Queries FilmGrab's public WordPress REST API (`film-grab.com/wp-json/wp/v2/posts`) returning Director, Cinematographer (DP), Year, and frame stills. |
| `shotdeck` | **ShotDeck** | Your active ShotDeck browser login | Builds structured ShotDeck filter queries (`framing`, `lighting`, `lens`, `mood`) with an **Open in ShotDeck** deep-link. |
| `unsplash` | **Unsplash** | Optional `UNSPLASH_ACCESS_KEY` | Reuses your instance Unsplash developer key for atmospheric reference photography. |

::: warning Strict Copyright & Anti-Bypass Policy on ShotDeck
ShotDeck sits behind a paid membership and Cloudflare protection. **PunchyPea never scrapes behind paywalls, never stores external user logins, and never bypasses Cloudflare or bot challenges.** Instead, `ShotDeckProvider` constructs deep-linked search queries that open in your own licensed browser session, paired with the **1-Click Shot Clipper** when you drop a frame file directly onto your canvas.
:::

## 1-Click Shot Clipper

At the top of the Shot Inspiration drawer (`apps/boards/services/shot_clipper.py`), clip any reference frame into your workspace Media Library and pin it straight onto the board in three ways:

1. **Public URL:** Paste a direct image URL or web page URL (extracts `og:image` / `twitter:image` meta tags).
2. **Drop Frame:** Drag-and-drop or upload a local PNG/JPEG/WebP still directly from your machine.
3. **Media Library Pick:** Reuse any existing workspace or org-shared visual asset (`media_asset_id`).

### SSRF Protection & Structured Shoot Specs
- **Safe Remote Fetch:** Every URL is validated via `is_safe_url` before connection and on every redirect hop (blocking private/loopback networks), enforces a **15 MB** image ceiling (`MAX_REMOTE_IMAGE_BYTES`) and **512 KB** HTML head limit (`MAX_REMOTE_HTML_BYTES`), imports the fetched frame into your workspace Media Library, and gracefully prompts for direct file drop if a remote host returns `401` or `403`.
- **Structured Cinematography Metadata:** Every clipped shot stores reusable `ShotInspiration` and `shot_ref` card fields (`framing`, `lighting`, `lens`, `camera_motion`, `film_source`, `director_dp`, `notes`) so camera and lighting plans stay tied directly to the reference frame.

## Idea ↔ Visual Canvas ↔ Composer Round-Trip

PunchyPea eliminates manual copy-pasting between pre-production and publishing:

1. **Idea → Canvas:** Click **Open Canvas** on any Idea card or Reader page to seed or open its linked pre-production board.
2. **Canvas → Composer (`Promote to Post`):** Click **Promote to Post** in the top-right bar of any board (`boards:promote_to_post`). PunchyPea compiles script notes, shot checklists, shot notes, and attached `MediaAsset` images into a new draft `Post` and takes you straight into `/workspace/<id>/compose/<post_id>/`.
3. **Agent Automation:** The exact same round-trip is available via MCP tools `idea_to_board`, `board_to_idea`, and `promote_board_to_post`, plus `punchypea://workspaces/{workspace_id}/boards/{board_id}/markdown` for clean Markdown context injection.

### Permissions
- **Viewing & Exporting:** Accessible to every workspace member (`owner` down through `client` and `viewer`).
- **Editing & Clipping:** Creating/updating/deleting boards, items, edges, clipping shots, and promoting to posts require the `create_posts` workspace permission.
