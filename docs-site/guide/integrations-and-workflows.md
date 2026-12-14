# Integrations & Native Workflows

PunchyPea ships built-in background automations powered by the existing `StudioWorker` (`general` lane) and encrypted organization-level API integrations. Zero external workflow engines (no Redis, Celery, or n8n) are required.

## Organization Integrations (`/organizations/integrations/`)

Organization owners and admins can manage optional third-party API keys under **Settings → Organization → Integrations**. All UI-entered credentials are encrypted at rest with AES-256-GCM (`ExternalIntegration`) and masked after saving.

| Integration | Key Fields | Unlocks |
|---|---|---|
| **YouTube Data API v3** (`youtube_data`) | `api_key` | Competitor Reference Lookup, Weekly Idea Discovery |
| **BYOK AI Provider** (`llm`) | `provider` (`openai` \| `anthropic` \| `gemini` \| `openrouter`), `api_key`, `model` | AI Analytics Commentary, Shot-Angle Extractor (Boards & Ideas), Video Pacing Visual Analysis |
| **TikTok Short-Form Research** (`tiktok_research`) | `provider` (`tikhub` \| `apify`), `api_key` | Short-Form Competitor Lookup, Weekly Trending Audio Radar |
| **Google Search Console** (`google_search_console`) | `site_url`, `credentials_json` | Search-Backed Idea Discovery |
| **Unsplash API** (`unsplash`) | `access_key` | Composer Stock Photos, Visual Canvas Shot Studio |
| **Drive Footage Visual Indexer** (`footage_indexer`) | `base_url`, optional `api_token` | Drive Footage Visual Search (`/workspace/<id>/media/drive-indexer/`), MCP footage search & import |

---

## Navigation & Workflows Hub (`/workspace/<workspace_id>/automations/`)

PunchyPea organizes the workspace sidebar around the creator lifecycle:

- **PLAN**: **Ideas** (`/workspace/<id>/create/`), **Canvas** (`/workspace/<id>/boards/`), and **Audio Radar** (`/workspace/<id>/audio/`)
- **PUBLISH**: **Publish** (`/workspace/<id>/calendar/`), **Social Inbox** (`/workspace/<id>/inbox/`), and **Notifications** (`/notifications/`)
- **GROW**: **Analytics** (`/workspace/<id>/analytics/`, when enabled) and **Workflows** (`/workspace/<id>/automations/`, always visible even on 0-channel workspaces)

The **Workflows Hub** gives creators a single 6-card overview of every workflow (`WF02A` through `WF06`), showing live readiness (**Ready**, **Free Baseline**, or **Needs API Key**), direct **Open →** links, and a **Recent Runs** activity table.

### Precedence & `.env` Overrides

PunchyPea resolves credentials in order:

1. **Deployment environment override** (for example `YOUTUBE_DATA_API_KEY`, `BYOK_LLM_API_KEY`, `UNSPLASH_ACCESS_KEY`) — shown as **Configured via .env**.
2. **Organization UI integration** stored in `ExternalIntegration` — shown as **Configured via UI**.
3. **Unconfigured** — actions stay visible and clearly disabled.

Each integration card includes a **Test Connection** button that runs a fast, bounded (`10s`) verification check and records the timestamp and result.

### Disabled-Until-Configured UX

Actions that require an external key stay visible in the UI instead of disappearing silently:

- **Hard-gated actions** (such as **Find Competitor References** on an Idea card) show a disabled button with a lock icon and deep-link to `/organizations/integrations/?highlight=<provider>&next=<return_url>` for organization admins, or `"Ask an organization admin to connect <Provider>"` for non-admin members.
- **Zero-key baseline workflows** (such as **Weekly Idea Discovery** via workspace RSS feeds, or **Weekly Analytics Digest** deterministic rollups) work out of the box with no API keys and show a compact upgrade pill to connect an optional key.

---

## Competitor Reference Lookup (Idea Cards)

Open any Idea in the **Idea Reader** (`/workspace/<workspace_id>/ideas/<idea_id>/`) and click **Find Competitor References** to search top-performing public videos matching the card's title and tags.

- **Background execution:** Enqueues an `AutomationRun` (`idea_reference_lookup`) on the `StudioWorker` `general` lane and polls via HTMX every 2 seconds until results arrive.
- **Structured storage:** Stores deduplicated `IdeaReference` rows (title, channel, view count, thumbnail, publish date, and URL) directly on the Idea rather than appending fragile markdown.
- **Automatic settlement poll:** In **Workspace Settings → Workflows & Automations**, enable automatic lookup (`workflows.idea_refs.auto_enabled`) and set `settle_minutes` (default `60`). Every 30 minutes, `poll_settled_idea_references` checks Ideas sitting in the `"Idea"` column past the settle window that have zero references yet.

---

## Weekly Idea Discovery

Click **Discover Ideas Now** on the **Create → Ideas** board (or enable `workflows.discovery.enabled` in Workspace Settings for the weekly background schedule):

- **Sources:** Queries YouTube Data API v3 for your configured `niche_queries` and/or pulls recent articles from your workspace's subscribed **Feeds** (`0`-key RSS fallback).
- **Deduplication:** Normalizes titles and checks existing `Source:` URLs across the workspace so duplicate candidates are skipped.
- **Suggested column:** Creates up to `5` new Idea cards per run in your configured target column (default `"Suggested"`, created automatically if missing) with a structured `## Why now` rationale.

---

## Weekly Analytics Digest

Open **Analytics** (`/workspace/<workspace_id>/analytics/`) and click **Generate Digest** in the **Weekly Insights** panel (or enable `workflows.weekly_digest.enabled` for weekly runs):

- **Deterministic baseline (`0` keys):** Aggregates `AccountInsightsSnapshot` and `PostInsightsSnapshot` across the last 7 days vs. the prior 7 days, computes deltas, ranks top and bottom performing posts, groups platform and category cohorts, and extracts viewer questions and keyword sentiment from synced `InboxMessage` comments.
- **Optional BYOK AI commentary:** When an organization `llm` key is connected and `workflows.weekly_digest.include_ai` is enabled, PunchyPea adds a concise editorial summary on top of the numeric digest.
- **In-app notifications:** Dispatches a `report_generated` notification via `apps.notifications` to workspace owners, managers, and editors.

---

## Shot-Angle Extractor (`WF02B`)

Open any **Canvas** board (`/workspace/<workspace_id>/boards/<board_id>/`) and switch the right-hand drawer to **Video Tools**, or open any **Idea** page (`/workspace/<workspace_id>/ideas/<idea_id>/`) and use **Extract Shot Angles to Canvas**:

- **Inputs:** Select any workspace video in your Media Library or upload an MP4/MOV/WebM clip (or pass a supported public URL when `ENABLE_VIDEO_URL_ANALYSIS=true` is enabled on the server).
- **8-frame contact sheet + Vision AI (`llm` required):** Uses `ffprobe` and `ffmpeg` to detect scene cuts, samples 8 opening frames (`A1`–`A8`), sends the numbered contact sheet to your organization's BYOK Vision LLM (`openai`, `openrouter`, `anthropic`, or `gemini`), and returns a **Hook Beat**, **Payoff Shot**, and `6–8` distinct camera angles (`framing`, `action`, `vertical_safe`, `must`).
- **Canvas output:** Saves extracted frame assets in Media Library, creates reusable `ShotInspiration` entries, and pins a **Shot-Angle Sheet** column with `shot_ref` cards onto the target Canvas board (automatically creating or reusing the Idea's linked Canvas board).

---

## Video Pacing & Style Brief (`WF04`)

Inside the Canvas **Video Tools** panel, click **Analyze Reference Pacing (WF04)** on any workspace video or uploaded clip to pin a **`style_brief` card** onto the board:

- **0-key deterministic baseline (always works):** Measures `Median Shot (s)`, `Tempo (BPM)` via pure-Python audio onset autocorrelation, `Hook Cut (s)`, `Payoff Cut (s)`, `Audio RMS / Peak (dBFS)`, and `Shots Analyzed` using local `ffmpeg` + `ffprobe`.
- **Optional Vision AI layer (`llm`):** When an organization `llm` key is configured, also analyzes the 8-frame contact sheet for `Vibe`, `Transitions`, `Text Density (%)`, and `Framing Notes`.

---

## Weekly Trending Audio Radar (`WF05`)

Open **Audio Radar** (`/workspace/<workspace_id>/audio/`) in the **PLAN** sidebar section:

- **Weekly sweep + manual scan:** Queries `TikTok Short-Form Research` (`tikhub` or `apify`) across your workspace's configured `regions` (default `US`, `GB`, `FR`) and `niche_queries`, automatically filtering out generic original-audio labels across 8 languages.
- **Deduplication & status tracking:** Ranks and deduplicates tracks per workspace (`TrendingAudioTrack`) with inline status switches (**Trending**, **Saved**, **Cleared**, **Used**) and filter tabs.
- **Background schedule:** Enable `workflows.trending_audio.enabled` in **Workspace Settings → Workflows & Automations** so `StudioWorker` (`general` lane) runs `run_weekly_trending_audio` automatically for due workspaces.
