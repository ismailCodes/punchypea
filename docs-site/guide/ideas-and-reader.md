# Ideas Board & Standalone Reader

Capture hooks, episode briefs, and rough production notes in a Kanban board—then read long-form scripts cleanly in the standalone **Idea Reader**, enforce optional column readiness rules, or launch directly into a 2D **Visual Canvas**.

## Kanban Ideas Board (`/workspace/<id>/create/`)

Open **Create Idea** in the left navigation rail to switch between three workspace tabs:

1. **Ideas:** Drag-and-drop Kanban columns (`IdeaGroup`) with card counts, cover thumbnails, tags, inline `Canvas` / `Open` links, and tag filtering.
2. **Templates:** Built-in and saved reusable caption/post structures ready to populate Composer drafts.
3. **Feeds:** Curated and custom RSS feeds (such as tech, creator economy, and art/media publications in `apps/composer/curated_feeds.py`) so writers can monitor sources and pull stories into new ideas.

<div class="pp-shot-grid">

![Kanban Ideas board with Backlog, Scripting, Ready to Record, and Editing & Grade columns](/images/desktop/ideas-board.png)

![Kanban Ideas board rendered cleanly on mobile viewport](/images/mobile/ideas-mobile.png)

</div>

Each Idea card stores:
- **Title & Markdown-lite Description** (headings, bullet lists, inline links, and metadata lines)
- **Tags** (clickable filter chips)
- **Kanban Column** (`IdeaGroup`) + sort position
- **Media Attachments** (`IdeaMedia` uploads or Media Library picks)
- **Linked Visual Canvas Board** (`Board.idea`) and **Promoted Draft Post** (`Idea.post`)

## Standalone Idea Reader

Clicking **Open** on any Idea card navigates to the full-page **Idea Reader** (`/workspace/<workspace_id>/ideas/<idea_id>/`). Instead of squeezing multi-section shooting briefs inside a narrow modal, the Reader renders structured headings (`## Concept & Curiosity Hook`, `## Visual Approach & Camera Blocking`, `## Lighting Diagram`), bullet lists, attached stills, status tags, and a primary **Open Canvas** button in one distraction-free layout.

![Standalone Idea Reader displaying structured sections, metadata tags, and Open Canvas CTA](/images/desktop/idea-reader.png)

### Idea ↔ Visual Canvas ↔ Post Round-Trip

- **Idea → Canvas:** Click **Open Canvas** from either the Kanban card or the Idea Reader (`boards:idea_open_canvas`). If no board is linked yet, PunchyPea seeds a starter **YouTube Pre-Production** board pre-populated with the Idea's title, description notes, and attached media assets.
- **Idea → Composer Draft:** Click **Create Post** (`ideas/<idea_id>/create-post/`) or ask an MCP agent to run `convert_idea_to_post` to carry the Idea's title, description, tags, and media straight into a draft `Post`.
- **Canvas → Idea:** Inside the Visual Canvas or via MCP (`board_to_idea`), export columns, checklists, and shot notes back into the linked Idea's Markdown description.

## Configurable Column Readiness Gate (`IDEA_GATE_*`)

Teams and automated pipelines often suffer when half-written cards get dragged into production (`Ready to Record` or `Ready to Edit`) without a hook, shot list, or thumbnail plan. PunchyPea ships a generic, opt-in **Kanban Column Readiness Gate** (`apps/composer/column_gate.py`).

::: info Disabled Out of the Box
Column gating is **completely off by default**. Standard installations let team members move cards freely across all columns until you explicitly configure `IDEA_GATE_WORKSPACES` and `IDEA_GATE_COLUMN`.
:::

When enabled, PunchyPea validates the card's markdown description before allowing moves into the target column—across **both** the Kanban drag-and-drop UI and the REST/MCP APIs (`HTTP 409` / structured MCP error listing every missing item).

### Gate Environment Variables

| Variable | Format | Purpose |
|---|---|---|
| `IDEA_GATE_WORKSPACES` | Comma-separated UUIDs or `*` | Which workspaces enforce the column gate (`*` applies to all). |
| `IDEA_GATE_COLUMN` | String (case-insensitive) | Target column name to guard (e.g., `Ready to Record`). |
| `IDEA_GATE_TEMPLATE_PATH` | File path | Optional Markdown template file whose lines count as unresolved placeholder text rather than completed content. |
| `IDEA_GATE_REQUIRED_SECTIONS` | Comma-separated headings | Headings (`## Heading`, `**Heading**`, or `Heading:`) that must be present and non-empty. |
| `IDEA_GATE_SECTION_ALIASES` | JSON dict | Maps alternate headings to a canonical section, e.g. `{"steps": "Method"}`. |
| `IDEA_GATE_NO_BLANK_SECTIONS` | Comma-separated headings | Sections checked against `IDEA_GATE_BLANK_PATTERN` so unresolved brackets like `[?]` block transition. |
| `IDEA_GATE_REQUIRED_FIELDS` | JSON dict | Maps a field label to a regex matching `Key: value` inline metadata lines (outside template defaults). |
| `IDEA_GATE_BLANK_PATTERN` | Regex string | Default: `\[\s*\??[^\]]{0,12}\]`. |

Example `.env` configuration for a production workspace:

```dotenv
IDEA_GATE_WORKSPACES=*
IDEA_GATE_COLUMN=Ready to Record
IDEA_GATE_REQUIRED_SECTIONS=Concept & Hook,Visual Approach,Lighting & Audio
IDEA_GATE_NO_BLANK_SECTIONS=Concept & Hook,Visual Approach
IDEA_GATE_REQUIRED_FIELDS={"Target Length":"target\\s+length","Lens":"lens"}
```

## Programmatic Access (`/api/v1/ideas/*` & MCP)

Agents and scripts can manage Kanban columns and briefs cleanly over either REST or MCP:

- **REST Endpoints (`apps/api/routers/ideas.py`):**
  - `GET /api/v1/ideas/groups/` — List Kanban columns and card counts
  - `GET /api/v1/ideas/` — List ideas (filter by `group` or `tag`)
  - `GET /api/v1/ideas/{idea_id}` — Fetch full card markdown, tags, and linked post/board metadata
  - `POST /api/v1/ideas/` — Create an idea (`create_posts` required; enforces `IDEA_GATE_*` if created directly in the gated column)
  - `PATCH /api/v1/ideas/{idea_id}` — Update title/description/tags or move columns (`create_posts` required; returns `409` with specific missing sections/fields if blocked by the gate)
- **MCP Tools (8):** `list_idea_groups`, `list_ideas`, `get_idea`, `create_idea`, `update_idea`, `delete_idea`, `idea_to_board`, `convert_idea_to_post`.
