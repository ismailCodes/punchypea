# REST API & MCP Reference

PunchyPea exposes both a **Django Ninja REST API** (`/api/v1/`) with live OpenAPI docs (`/api/v1/docs`) and a **Streamable HTTP MCP `2025-03-26` Server** (`/api/v1/mcp`). Both share the exact same authentication, workspace resolver, RBAC intersection, rate limits, and `ApiKeyAuditLog`.

## Authentication & Scoping

- **API Keys (`Authorization: Bearer bb_studio_...`):** Issued by Org Owners/Admins under **Settings → MCP & AI Studio** (`/organizations/api-keys/`). Keys support `single_workspace`, `selected_workspaces`, or `all_workspaces`, plus `allowlist` vs `workspace_only` (`0` accounts).
- **OAuth 2.1 + PKCE (`S256`) + DCR:** Available on `/api/v1/mcp` via `/oauth/authorize/`, `/oauth/token/`, `/oauth/revoke_token/`, `/oauth/register`, `/.well-known/oauth-authorization-server`, and `/.well-known/oauth-protected-resource/api/v1/mcp`. Dynamically resolves all active workspaces the user holds membership in.
- **Target Workspace Selection:** Pass optional `workspace_id` or `workspace_slug` parameters on MCP tool calls, or `?workspace_id=` / `X-Workspace-Id` on REST requests.
- **Cloudflare `User-Agent` Note:** Always set a descriptive `User-Agent` (e.g., `User-Agent: my-agent/1.0`) in scripts; Cloudflare Browser Integrity Check blocks Python's `Python-urllib/3.x` default with `403` (`error code: 1010`).

## Shared Rate Limits (REST + MCP Combined)

| Tier | Limit | Header / Notes |
|---|---|---|
| **Per-key writes** | `120 / min` | HTTP `429` includes `tier`, `Retry-After`, `X-RateLimit-Limit`, `X-RateLimit-Remaining`. |
| **Per-key reads** | `300 / min` | Refused `429` calls do not consume hourly/daily budget. |
| **Workspace aggregate writes** | `1,000 / min` | Shared across all keys targeting that workspace. |
| **Per-key hourly cap** | `1,000 / hour` | Counts every REST call + JSON-RPC call (including `ping`, `tools/list`) over fixed UTC hours. |
| **Per-key daily cap** | `20,000 / day` | Fixed UTC day ceiling. |

---

## REST API Endpoints (`/api/v1/`)

Post creation, media uploads, and inbox reply creation accept `idempotency_key` (body) or `Idempotency-Key` (header) for safe retries.

| Method & Path | Summary | Permission Gate |
|---|---|---|
| `GET /api/v1/me/` | Inspect caller scope (`single`, `selected`, `all_workspaces`) & live permissions | Authenticated |
| `GET /api/v1/workspaces/` | List accessible workspaces, roles, permissions, and counts | Authenticated |
| `GET /api/v1/accounts/` | List allowlisted connected social accounts + capability metadata | Authenticated |
| `POST /api/v1/posts/` | Create a draft or scheduled post | `create_posts` (+ `publish_directly` if scheduled) |
| `GET /api/v1/posts/{post_id}` | Read single post & per-platform children | Read scope |
| `PATCH /api/v1/posts/{post_id}` | Update draft fields | `create_posts` |
| `POST /api/v1/posts/{post_id}/schedule` | Schedule a draft post | `create_posts` + `publish_directly` |
| `POST /api/v1/posts/{post_id}/cancel` | Revert a scheduled post to draft | `create_posts` |
| `POST /api/v1/media/` | Upload media asset (`multipart/form-data`) | `upload_media` |
| `GET /api/v1/media/` & `GET /api/v1/media/{media_id}` | List or inspect media assets | Read scope |
| `GET /api/v1/analytics/accounts/{account_id}` | Channel summary (`7` to `90` days) | `view_analytics` |
| `GET /api/v1/analytics/posts/{post_id}` | Per-post analytics breakdown | `view_analytics` |
| `GET /api/v1/inbox/` & `GET /api/v1/inbox/{message_id}` | List or read inbox threads | `use_inbox` |
| `POST /api/v1/inbox/{message_id}/replies` | Draft reply (or `send: true` to send immediately) | `use_inbox` (+ `reply_from_inbox`) |
| `PATCH /api/v1/inbox/replies/{reply_id}` & `DELETE ...` | Edit or discard draft reply | `use_inbox` |
| `POST /api/v1/inbox/replies/{reply_id}/send` | Deliver draft reply | `reply_from_inbox` |
| `GET /api/v1/ideas/groups/` | List Kanban columns and card counts | Read scope |
| `GET /api/v1/ideas/` & `GET /api/v1/ideas/{idea_id}` | List or retrieve Idea cards | Read scope |
| `POST /api/v1/ideas/` & `PATCH /api/v1/ideas/{idea_id}` | Create or update/move Idea (`409` if `IDEA_GATE_*` blocks) | `create_posts` |
| `POST /api/v1/mcp` (also `/api/v1/mcp/`) | JSON-RPC 2.0 Streamable HTTP MCP transport | OAuth 2.1 or API Key |

---

## Streamable HTTP MCP Protocol (`POST /api/v1/mcp`)

Implemented JSON-RPC 2.0 methods (`apps/mcp/transport.py` & `protocol.py`):
- `initialize`, `ping`
- `tools/list`, `tools/call` (validated via `Draft202012Validator`)
- `resources/list`, `resources/templates/list`, `resources/read`
- `prompts/list`, `prompts/get`

---

## Complete Catalog of All 61 MCP Tools

Legend: **RO** = `readOnlyHint`, **D** = `destructiveHint`, **Id** = `idempotentHint`, **OW** = `openWorldHint`.

### Workspaces & Cross-Workspace (`4` tools)

| Tool | Flags | Required Permission | Purpose |
|---|---|---|---|
| `list_workspaces` | `RO`, `Id` | Live membership | List accessible workspaces (including 0-account ones), roles, permissions, and counts. |
| `get_workspace_overview` | `RO`, `Id` | Live membership | Workspace summary: settings, permissions, recent boards, ideas, upcoming posts, events. |
| `get_cross_workspace_agenda` | `RO`, `Id` | Live membership | Aggregate scheduled posts, draft proposals, custom events, and pending approvals across workspaces. |
| `search_workspace_content` | `RO`, `Id` | Live membership | Search boards, ideas, allowlisted posts, and media across accessible workspaces. |

### Visual Canvas (`13` tools)

| Tool | Flags | Required Permission | Purpose |
|---|---|---|---|
| `list_board_templates` | `RO`, `Id` | Live membership | List starter templates (`youtube_preproduction`, `moodboard`, `blank`). |
| `list_boards` | `RO`, `Id` | Live membership | List active Visual Canvas boards across accessible workspaces. |
| `get_board` | `RO`, `Id` | Live membership | Fetch full board graph (cards, columns, unsorted tray, SVG connectors, sub-boards, optional Markdown). |
| `create_board` | `W` | `create_posts` | Create a new board from a template (`workspace_id`/`workspace_slug` required if multi-workspace). |
| `update_board` | `W`, `Id` | `create_posts` | Update board title, description, viewport, or linked Idea. |
| `delete_board` | `W`, `D` | `create_posts` | Archive (soft-delete) a Visual Canvas board. |
| `create_board_item` | `W` | `create_posts` | Create note, column, checklist, shot_ref, image, link, swatch, or subboard item. |
| `update_board_item` | `W`, `Id` | `create_posts` | Update item title/payload/color/coordinates or move into/out of a column or unsorted tray. |
| `delete_board_item` | `W`, `D` | `create_posts` | Delete item or column (detaching child cards onto the canvas). |
| `create_board_edge` | `W` | `create_posts` | Draw a directed SVG connector arrow between two board items. |
| `delete_board_edge` | `W`, `D` | `create_posts` | Delete an SVG connector arrow. |
| `board_to_idea` | `W` | `create_posts` | Export a Visual Canvas board into a structured Markdown Composer Idea. |
| `promote_board_to_post` | `W` | `create_posts` | Compile script notes, checklists, shot refs, and media into a Composer draft Post. |

### Shot Inspiration (`2` tools)

| Tool | Flags | Required Permission | Purpose |
|---|---|---|---|
| `search_shot_inspiration` | `RO`, `Id`, `OW` | Live membership | Search `curated`, `filmgrab`, `shotdeck`, `unsplash`, or `all` by mood, framing, lighting, or lens. |
| `clip_shot_to_board` | `W`, `OW` | `create_posts` | Save a cinematography still (URL, MediaAsset, or search hit) with framing, lighting, lens, and set notes into the library and pin to board. |

### Ideas (`8` tools)

| Tool | Flags | Required Permission | Purpose |
|---|---|---|---|
| `list_idea_groups` | `RO`, `Id` | Live membership | List Kanban columns on workspace Ideas boards. |
| `list_ideas` | `RO`, `Id` | Live membership | List Idea cards with column, tag, and keyword filters. |
| `get_idea` | `RO`, `Id` | Live membership | Retrieve Idea details (`internal_notes` redacted unless `create_posts` held). |
| `create_idea` | `W` | `create_posts` | Create Idea card (honors `IDEA_GATE_*`). |
| `update_idea` | `W`, `Id` | `create_posts` | Edit Idea title, markdown description, tags, or move columns (`IDEA_GATE_*` enforced). |
| `delete_idea` | `W`, `D` | `create_posts` | Permanently delete an Idea card. |
| `idea_to_board` | `W` | `create_posts` | Seed or return the linked Visual Canvas board for an Idea. |
| `convert_idea_to_post` | `W` | `create_posts` | Promote an Idea card directly into a Composer draft Post scoped to allowlisted accounts. |

### Accounts & Publishing (`8` tools)

| Tool | Flags | Required Permission | Purpose |
|---|---|---|---|
| `list_accounts` | `RO`, `Id` | Live membership + allowlist | List allowlisted accounts with `char_limit`, `escaped_chars`, `needs_title`, `supports_first_comment`, `requires_video`, `requires_media`. |
| `get_post` | `RO`, `Id` | Read scope | Retrieve aggregate Post & per-platform child status. |
| `list_posts` | `RO`, `Id` | Read scope | List posts across accessible workspaces and allowlisted channels. |
| `create_draft` | `W` | `create_posts` + allowlist | Save draft post with optional non-binding `proposed_publish_at`. |
| `update_draft` | `W`, `Id` | `create_posts` (+ `publish_directly` to re-time) | Edit caption, title, `first_comment`, `internal_notes`, tags, media, or `proposed_publish_at`. |
| `schedule_post` | `W`, `OW` | `create_posts`, `publish_directly` + allowlist | Create and schedule a post at a UTC timestamp. |
| `schedule_draft` | `W`, `OW` | `create_posts`, `publish_directly` + allowlist | Transition an existing draft to `scheduled` at a UTC timestamp. |
| `cancel_post` | `W` | `create_posts` | Cancel a scheduled post back to `draft`. |

### Media Library & Drive Footage Indexer (`8` tools)

| Tool | Flags | Required Permission | Purpose |
|---|---|---|---|
| `search_media` | `RO`, `Id` | Live membership | Search workspace and org-shared media assets. |
| `get_media` | `RO`, `Id` | Live membership | Poll `processing_status` (`pending` → `completed`). |
| `upload_media` | `W` | `upload_media` | Upload small media (`<= 1 MB` raw / `~1.3 MB` base64) directly. |
| `request_media_upload` | `W` | `upload_media` | Step 1 for large media (`> 1 MB`): obtain short-lived presigned upload POST. |
| `finalize_media_upload` | `W`, `Id` | `upload_media` | Step 2: validate MIME magic bytes & quota, register `MediaAsset`. |
| `get_drive_indexer_status` | `RO`, `Id` | Live membership | Check the Drive Footage Visual Indexer sidecar backend, indexed counts, folders, and Spark quota. |
| `search_drive_footage` | `RO`, `Id` | Live membership | Search indexed Google Drive video clips by visual scene, object, or mood using SigLIP 2 embeddings. |
| `import_drive_clip_to_media` | `W`, `OW` | `upload_media` | Download a matched Drive clip via the Footage Indexer sidecar into the workspace Media Library. |

### Calendar & Queues (`4` tools)

| Tool | Flags | Required Permission | Purpose |
|---|---|---|---|
| `get_calendar_agenda` | `RO`, `Id` | Live membership | Read scheduled posts, draft proposals, and custom events over up to 90 days. |
| `list_queues` | `RO`, `Id` | Live membership | List publishing queues and recurring `PostingSlot`s. |
| `create_calendar_event` | `W` | `create_posts` | Add a custom milestone bar on a workspace calendar (works with `0` channels). |
| `enqueue_post` | `W`, `OW` | `create_posts`, `publish_directly` | Place post into next free recurring slot (or top with `priority=true`). |

### Approvals (`4` tools)

| Tool | Flags | Required Permission | Purpose |
|---|---|---|---|
| `list_approval_queue` | `RO`, `Id` | Live membership | List posts awaiting review, client approval, changes, or on hold + audit entries. |
| `submit_post_for_review` | `W` | `create_posts` | Submit draft or revised post/channel for approval review. |
| `review_post` | `W` | `approve_posts` | Execute `approve`, `request_changes`, `reject`, `request_hold`, or `resume_hold`. |
| `add_post_comment` | `W` | `create_posts` or `approve_posts` (`internal` requires `create_posts`) | Post internal team or external client-visible comment (with `@mentions` and threading). |

### Analytics (`2` tools)

| Tool | Flags | Required Permission | Purpose |
|---|---|---|---|
| `get_account_analytics` | `RO`, `Id` | `view_analytics` + allowlist | Rolling 7 to 90 day channel summary, daily sparklines, and follower growth. |
| `get_post_analytics` | `RO`, `Id` | `view_analytics` + allowlist | Per-post metrics breakdown and daily since-publish sparklines. |

### Unified Inbox (`6` tools)

| Tool | Flags | Required Permission | Purpose |
|---|---|---|---|
| `list_inbox_messages` | `RO`, `Id` | `use_inbox` + allowlist | List inbound comments, mentions, DMs, and reviews newest first. |
| `get_inbox_message` | `RO`, `Id` | `use_inbox` + allowlist | Retrieve message and full reply thread. |
| `create_reply_draft` | `W` | `use_inbox` + allowlist | Save a human-reviewable draft reply without sending. |
| `update_reply_draft` | `W`, `Id` | `use_inbox` + allowlist | Replace body of a draft or failed reply. |
| `discard_reply_draft` | `W`, `D` | `use_inbox` + allowlist | Delete a draft or failed reply. |
| `send_reply` | `W`, `OW` | `reply_from_inbox` + allowlist | Deliver reply to platform (honors Meta 24h customer window). |

### Intelligence (`2` tools, opt-in)

| Tool | Flags | Required Permission | Purpose |
|---|---|---|---|
| `get_intelligence_status` | `RO`, `Id` | Live membership | Inspect org Intelligence readiness, plan, and supported operations. |
| `intelligence_analyze` | `W`, `OW` | `use_intelligence` + active org subscription | Run `score_packaging`, `score_video_hook`, `benchmark_channel`, `benchmark_video`, `research_content_gaps`, `list_niches`, `usage`. |

---

## MCP Resources (`3` Static + `6` URI Templates)

**Static Resources (`resources/list`):**
- `punchypea://workspaces` (`application/json`): Accessible workspaces, roles, permissions, accounts, and counts.
- `punchypea://agenda/cross-workspace` (`application/json`): 14-day cross-workspace schedule, custom events, drafts, and approval queue.
- `punchypea://shot-providers` (`application/json`): Configured Shot Inspiration adapters and filter options.

**Resource Templates (`resources/templates/list`):**
- `punchypea://workspaces/{workspace_id}/overview` (`application/json`)
- `punchypea://workspaces/{workspace_id}/boards/{board_id}` (`application/json`)
- `punchypea://workspaces/{workspace_id}/boards/{board_id}/markdown` (`text/markdown`)
- `punchypea://workspaces/{workspace_id}/calendar` (`application/json`)
- `punchypea://workspaces/{workspace_id}/ideas` (`application/json`)
- `punchypea://workspaces/{workspace_id}/intelligence` (`application/json`)

## MCP Workflow Prompts (`5` Prompts)

1. **`plan_video_from_brief`** (`topic`, optional `workspace_slug`, `target_platform`): Spins up a `youtube_preproduction` board, searches & clips shot references with framing and lighting notes, populates beats/checklists, and offers Composer promotion.
2. **`weekly_cross_workspace_roundup`** (optional `days`, `focus`): Executive roundup across all workspaces covering schedule, approvals, inbox, and analytics deltas.
3. **`build_shot_moodboard`** (`concept`, optional `visual_mood`, `workspace_slug`): Curates a `moodboard` canvas with multi-provider frame searches, framing/lens references, lighting notes, and SVG flow arrows.
4. **`repurpose_top_post`** (optional `post_id`, `target_platforms`, `workspace_slug`): Audits top-performing posts and creates channel-adapted drafts respecting `char_limit` and `escaped_chars`.
5. **`triage_approvals_and_inbox`** (optional `workspace_slug`): Surfaces approval blockers and stages `create_reply_draft` responses for human confirmation without auto-sending.
