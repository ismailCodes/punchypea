# Visual Calendar & YouTube Schedule Sync

Schedule posts visually across Month, Week, Day, and full-width List modes, configure recurring channel slots, shield sensitive titles on live calls, and mirror YouTube scheduled uploads directly onto your calendar.

## Visual Calendar & Publish List (`/workspace/<id>/calendar/`)

Click **Publish** in the left rail to switch between **Calendar** (Month / Week / Day) and **List** (Queue, Drafts, Approvals, Sent tabs).

<div class="pp-shot-grid">

![PunchyPea Visual Calendar Month view with L/S/P format badges, custom events, Hide titles toggle, and status legend](/images/desktop/calendar.png)

![PunchyPea Visual Calendar rendered on mobile with format chips, status legend, and filters](/images/mobile/calendar-mobile.png)

</div>

### Calendar Features Built for Daily Production
- **`L` / `S` / `P` Format Badges:** Every chip displays a crisp thumbnail alongside `L` (Long video), `S` (Short `<= 180s` vertical/square), or `P` (Post) plus the live workflow status color (`Draft`, `Pending Review`, `Approved`, `Scheduled`, `Publishing`, `Published`, `Failed`).
- **Hide Titles Toggle:** Click **Hide titles** in the top bar (`Calendar` & `List`) to mask post titles across the schedule grid—saved in browser `localStorage` so screen shares and client calls never leak unreleased hooks or other campaigns.
- **Drag-and-Drop Rescheduling & Touch Support:** Drag scheduled or queued chips across calendar days (with touch-hold support on mobile/tablets) to update publish times cleanly.
- **Custom Calendar Events:** Add launch milestones, shoot days, or dark-out windows (`CustomCalendarEvent`) directly on the calendar—even on `0`-account pre-production workspaces, or automate them via MCP `create_calendar_event`.
- **Cross-Workspace Calendar (`/organizations/...`):** Organization users can open **All Calendars** to inspect schedules across every workspace in the organization, color-coded by workspace.

## Recurring Queues & Posting Slots

Instead of picking manual dates for every recurring post, define weekly **Posting Slots** (`PostingSlot`) grouped into named **Queues** (`Queue`):

1. Configure days and local workspace timestamps (using `workspace.effective_timezone`) inside **Calendar → Queues**.
2. In the Composer—or via MCP (`enqueue_post`)—click **Add to Queue** (`Next available` or `priority=true` to jump to the front of the queue).
3. PunchyPea assigns the next unbooked slot automatically without colliding with existing queued posts.

## Reliable Background Publishing (`run_studio_worker`)

PunchyPea runs a dedicated two-thread database-backed worker (`python manage.py run_studio_worker`) with **zero Redis dependency**:

- **Thread 1 (Publishing Lane):** Polls due scheduled posts, dispatches platform publishes concurrently (bounded by `PUBLISHER_MAX_CONCURRENT_POSTS=4` and `PUBLISHER_MAX_CONCURRENT_PLATFORM_PUBLISHES=6` so peak DB usage stays within PostgreSQL's 20-connection entry ceiling), and runs `confirm_pending_publishes` every 60 seconds to resolve asynchronous transcodes like TikTok.
- **Thread 2 (Maintenance Lane):** Handles inbox syncs, analytics snapshots, health checks, and cleanup sweeps.
- **No Silent Publish Limbo:** Timeout thresholds (`PUBLISHER_STALE_PUBLISHING_TIMEOUT=900`, `PUBLISHER_PUBLISH_CONFIRM_TIMEOUT=1800`, `PUBLISHER_UNCONFIRMED_TIMEOUT=21600`) ensure stuck uploads surface explicitly as `Failed` with error details rather than retrying blindly into duplicates.

## YouTube Schedule Sync (`sync_youtube_schedule`)

Creators frequently upload long-form videos to YouTube via PunchyPea (or directly in Studio) as `private` with a scheduled `publishAt` premiere/go-live timestamp. Because YouTube accepts the upload immediately, the underlying `PlatformPost` is already marked `published`—which would normally hide its future go-live date from your Queue and Calendar.

PunchyPea solves this with `apps/youtube_sync` (`YouTubeSchedule`):

```bash
python manage.py sync_youtube_schedule
```

### How `sync_youtube_schedule` Works
1. **Read-Only Mirroring:** Queries `https://www.googleapis.com/youtube/v3/videos?part=status` in batches of up to `50` video IDs per request—never mutating remote YouTube videos or overwriting `PlatformPost`.
2. **Tracks `privacy`, `publish_at`, and `live_at`:** While a video remains `private` with a `publishAt` date, it appears cleanly on the calendar go-live day and inside **Queue**. Once YouTube flips it to `public` (and clears `publishAt`), `live_at` preserves the original scheduled launch timestamp.
3. **Deleted Video Detection:** If a video was removed from YouTube (`status is None`), `privacy` records `"missing"` and clears stale `publish_at` state.

::: tip Protecting Your YouTube Data API Quota (10,000 units/day)
YouTube grants `10,000` Data API units per OAuth client per Pacific day, shared across all connected channels. While `sync_youtube_schedule` uses cheap batched `videos.list` calls (1 unit per 50 videos), routine inbox comment polling defaults to an `INBOX_YOUTUBE_MIN_POLL_SECONDS=1800` (30-minute) floor per channel rather than 5 minutes so 10+ connected channels never exhaust your daily quota before noon.
:::
