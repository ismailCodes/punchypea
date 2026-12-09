# Unified Inbox & Client Approvals

Clear comments, mentions, DMs, and reviews across every connected channel from one split-pane inbox. Route video cuts through multi-stage approvals with **HTTP 206 byte-range previews** and **30-day passwordless client magic links**.

## Unified Social Inbox (`/workspace/<id>/inbox/`)

Open **Social Inbox** in the left rail to filter incoming activity by **All / My Queue / Unassigned**, search query, platform, message type (`Comment`, `Mention`, `Direct Message`, `Review`), status (`Unread`, `Open`, `Resolved`, `Archived`), and sentiment (`Positive`, `Neutral`, `Negative`).

<div class="pp-shot-grid">

![Split-pane Social Inbox showing sentiment badges, SLA countdown/overdue pills, internal team notes, saved replies, and draft reply composer](/images/desktop/inbox.png)

![Mobile Unified Social Inbox thread list with filter dropdowns, Select all bulk bar, and SLA countdowns](/images/mobile/inbox-mobile.png)

</div>

### Inbox Triage & Automation Features
- **SLA Tracking (`InboxSLAConfig`):** Set per-workspace `target_response_minutes` (default `120`) and `auto_resolve_on_reply=true`. Messages automatically show countdown timers (`47m left`) or red `overdue` warnings (`40m overdue`).
- **Internal Team Notes (`InternalNote`):** Switch to **Internal Note** in the reply box to leave amber-highlighted guidance for teammates (`@mentions`, LUT links, escalation context) that is never posted externally.
- **Saved Replies (`SavedReply`):** Store reusable workspace templates supporting dynamic substitution variables: `{sender_name}`, `{account_name}`, and `{post_url}`.
- **Reply Drafts & Bulk Actions:** Stage `draft` replies for teammate review before hitting **Send Reply**, or toggle **Select all** to bulk-assign, bulk-resolve, or archive loaded messages.
- **Real-Time Webhooks + Backfill & Diagnostics:** Meta webhooks (`webhooks/facebook/`, `webhooks/instagram_login/`) run alongside 5-minute polling (`30`-minute floor for YouTube to protect daily API quota). Recover missed history anytime with `python manage.py backfill_inbox --days 30` or inspect broken subscriptions via `diagnose_facebook` and `diagnose_instagram_messages`.

::: info Meta 24-Hour Reply Window vs. Human Agent Mode
Programmatic REST and MCP calls strictly enforce Meta's **24-hour customer reply window** (agents can always save `create_reply_draft` after 24h for a human to review, never bypass it). Human operators inside the web inbox can reply up to 7 days only after Meta approves **Human Agent** access for your app and an administrator sets `PLATFORM_FACEBOOK_HUMAN_AGENT_ENABLED=true` or `PLATFORM_INSTAGRAM_HUMAN_AGENT_ENABLED=true`.
:::

## Multi-Stage Approvals & Client Portal

Configure each workspace's `approval_workflow_mode` inside **Workspace Settings → Approvals**:

1. **`none`:** Posts go straight to Queue / Scheduled without review gates.
2. **`optional`:** Creators can submit sensitive drafts for review when needed.
3. **`required_internal`:** Every scheduled post must be approved by a member with `approve_posts` (`owner` or `manager`) before entering the publish queue.
4. **`required_internal_and_client`:** Passes internal editorial sign-off first (`Pending Review`), then advances to external stakeholder sign-off (`Pending Client`).

![Publish Approvals Queue displaying Changes Requested, Pending Review, and Pending Client rows with Short/Long badges, Preview button, View changes diff, and shared-with-client comment thread](/images/desktop/approvals.png)

### Built for Video Reviewers & Agencies
- **Preview Modal with 720p Default + Original Toggle (`HTTP 206` Scrubbing):** Clicking **Preview** opens an inline video player served over `serve_ranged` (`HTTP 206 Partial Content`, `16 MB` max chunks, `script-src 'none'`). Video uploads automatically generate **720p (~2 Mbps) H.264/AAC proxies** on `StudioWorker` (or via `python manage.py make_previews` / on-demand generation) so 4K originals never stall reviewers on cellular connections, and a **`720p` / `Original`** toggle inside the preview modal lets reviewers inspect the full-resolution source footage anytime while preserving playback position.
- **Word-Level Version Diffs:** Click **View changes** (`v2`, `v3`) to inspect exact caption and media revisions between approval rounds.
- **Visibility-Scoped Comment Threads:** Post `internal` comments (hidden from `client` and `viewer` roles and external portal users) or toggle **shared with client** (`external`) so feedback stays separated.
- **Approve, Request Changes, Reject & Hold/Resume:** Pause an approved post temporarily (`Put on Hold`) or resume (`Resume`) without losing its audit trail (`ApprovalAction`), or batch-select rows for multi-post approval.

### 30-Day Passwordless Magic-Link Client Portal (`/portal/`)

In **Workspace Settings → Client Portal**, generate **30-day passwordless magic links** (`MagicLinkToken`) for external clients:

- Clients open their private portal URL without creating passwords or remembering logins.
- They can stream review videos inline, compare version notes, leave external comments, **Approve**, **Request Changes**, **Reject**, or **Put on Hold** on `Pending Client` deliverables, and view published posts with internal agency notes completely redacted.
