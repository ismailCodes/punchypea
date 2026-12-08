# Cross-Channel Analytics

Read native channel metrics across **7D, 30D, and 90D** windows, inspect daily trend charts, sort individual post performance, and rely on honest attribution that distinguishes first-party platform metrics from computed ratios.

## Channel Overview & Trend Charts (`/workspace/<id>/analytics/`)

Open **Analytics** in the left rail to switch across any connected channel in your workspace and toggle between **`7D`**, **`30D`** (default), and **`90D`** lookback windows.

<div class="pp-shot-grid">

![Analytics 30-day dashboard showing Reach, Views, Engagement Rate with CALCULATED BY PUNCHYPEA attribution, and interactive trend chart](/images/desktop/analytics-30d.png)

![Analytics view on mobile viewport with responsive metric tabs and daily curve](/images/mobile/analytics-mobile.png)

</div>

### What the Dashboard Shows
- **Hero KPI Cards & Sparklines:** Primary channel metric (e.g., `Reach`, `Views`) alongside follower totals, period growth (`New Followers`), likes, comments, saves, and shares with percentage deltas vs. the immediately preceding window.
- **Explicit Attribution (`CALCULATED BY PUNCHYPEA`):** Whenever a platform API does not report a ratio natively (such as Instagram's combined engagement rate `(Likes + Comments + Saves + Shares) ÷ Views` or period-over-period % changes), PunchyPea labels the card explicitly (`Calculated by PunchyPea`) so analysts and clients never mistake derived formulas for native platform numbers.
- **Interactive Hero Trend Chart:** Switch the daily area chart directly between `Reach`, `Views`, `Likes`, `Comments`, `Saves`, and `Shares` across `7D`, `30D`, or `90D`. Missing days render as true breaks (`null`) rather than interpolating fake numbers.

![Analytics 90-day view demonstrating long-horizon reach growth and daily metric chart](/images/desktop/analytics-90d.png)

## YouTube Native Reports (`YouTubePeriodReport`)

YouTube analytics follows strict channel reporting fidelity (`apps/analytics/youtube_reports.py`):

- **Metrics Tracked:** Views, total watch time, average percentage viewed, likes, comments, shares, and subscribers gained.
- **Pacific Calendar Windows:** `7`, `30`, and `90`-day windows always align to **`America/Los_Angeles` (Pacific)** calendar dates ending **yesterday**, matching YouTube Studio's reporting cutoff.
- **Whole-Period Native Totals (`180`-day daily cache):** Headline period figures and averages come straight from YouTube Analytics API period queries (`YouTubePeriodReport`) rather than averaging daily percentages. Missing daily reports remain unavailable—PunchyPea never back-calculates missing daily gaps from lifetime totals, and never fabricates a synthetic YouTube engagement rate.
- **24-Hour Freshness Guard:** `sync_channel_reports` avoids redundant YouTube Analytics API calls within 24 hours unless explicitly forced, and isolates updates inside atomic generation checks so revoked authorizations clean up cleanly.

## Interactive All-Posts Table & Slide-Out Post Drawer

Below the hero chart sits the workspace **All posts** table (`_post_table.html`):

- **Filter & Sort:** Narrow rows by lookback window (`7D`, `30D`, `90D`, `All`), content format/type, or sort descending/ascending by primary platform metric or publish date.
- **Slide-Out Post Detail Drawer:** Clicking any row fetches `/workspace/<id>/analytics/post/<post_id>/` via HTMX to inspect that post's thumbnail, published caption, per-platform breakdown, latest native metrics, and daily since-publish sparkline without leaving the page.

## Programmatic Analytics (REST & MCP)

Both REST and MCP expose the same workspace-scoped analytics engines for keys holding `view_analytics` and channel allowlist access:

- **REST API:**
  - `GET /api/v1/analytics/accounts/{account_id}` (`?days=7..90`)
  - `GET /api/v1/analytics/posts/{post_id}`
- **MCP Tools:** `get_account_analytics`, `get_post_analytics`
