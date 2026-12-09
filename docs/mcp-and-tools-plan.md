# PunchyPea Multi-Workspace MCP & AI Studio — Feasibility, Security & Architecture Plan

## 1. Executive Summary & v1 Audit

PunchyPea already ships a strong Agent API & MCP v1 foundation:
- **Streamable HTTP MCP Transport (`apps/mcp/transport.py`, `apps/mcp/protocol.py`):** JSON-RPC 2.0 over `POST /api/v1/mcp` (plus `/api/v1/mcp/`), enforcing `Draft202012Validator` against published tool `inputSchema`, per-message rate limiting, and audit/usage telemetry.
- **Bearer & OAuth 2.1 Auth (`apps/api/auth.py`, `apps/oauth_server/`):** Supports HMAC-hashed `bb_studio_<secret>_<lookup8>` API keys (`ApiKeyAuth`) and OAuth 2.1 Authorization Code + PKCE (`S256` only via `S256OnlyOAuth2Validator`) + RFC 7591 DCR + RFC 8414 / RFC 9728 discovery (`McpAuth`).
- **REST API (`apps/api/`):** Django Ninja routers for `/me`, `/accounts`, `/posts`, `/media`, `/analytics`, `/inbox`, and `/ideas`, backed by `ApiKeyUsageHourly` caps and `IdempotencyRecord`.

### Audited v1 Gaps & Limitations
1. **Single-Workspace Hard-Lock:**
   - `ApiKey.workspace` (`apps/api_keys/models.py`) is a non-null `ForeignKey("workspaces.Workspace")`. A single key cannot span multiple workspaces or dynamically follow an issuer's accessible workspaces.
   - `OAuthMcpActor` (`apps/api/auth.py`) pins a single `membership` from `user.last_workspace_id` (falling back to earliest joined). An OAuth caller cannot list accessible workspaces or target Workspace B while working in Workspace A.
2. **Mandatory Social Account Gate Blocks Pre-Production Workspaces:**
   - `services.issue_api_key` and `services.update_api_key` (`apps/api_keys/services.py`) reject `social_accounts=[]`. Workspaces with `0` connected social accounts cannot mint an API key to manage Visual Canvas boards, Shot Inspiration, Ideas, Media, or Calendar plans.
   - `templates/api_keys/_workspace_options.html` disables key issuance when `accounts` is empty.
3. **Protocol & Domain Coverage Gaps:**
   - `apps/mcp/protocol.py` & `apps/mcp/transport.py` only implement `initialize`, `ping`, `tools/list`, and `tools/call`; `resources/list`, `resources/templates/list`, `resources/read`, `prompts/list`, and `prompts/get` are explicitly rejected in `_SPEC_METHODS_WEDONT_SERVE`.
   - `apps/mcp/tools.py` emits no MCP `annotations` (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`).
   - Only 20 tools exist (`list_accounts`, posts/drafts, media, analytics, inbox). There are **zero** MCP tools for:
     - **Workspaces & Cross-Workspace Navigation** (`apps/workspaces`, `apps/organizations`)
     - **Visual Canvas & Shot Inspiration** (`apps/boards`: boards, templates, cards/columns/notes/checklists/swatches/sub-boards, SVG connectors, shot provider search, 1-click Shot Clipper, board-to-post promotion, Idea <-> Canvas round-trip)
     - **Ideas & Draft Editing** (`apps/composer`: `IdeaGroup`, `Idea`, `IDEA_GATE_*` readiness gate, `Post` editing parity with REST `PATCH /posts/{id}`)
     - **Calendar & Queues** (`apps/calendar`: `CustomCalendarEvent`, `Queue`, `PostingSlot`, agenda)
     - **Approvals** (`apps/approvals`: `submit_for_review`, `approve_post`, `request_changes`, `reject_post`, `request_hold`, `resume_hold`, `PostComment`)
     - **Intelligence** (`apps/intelligence`: deployment/subscription status & gated `IntelligenceAPIClient` tools)

---

## 2. Multi-Workspace Auth, Scoping & Security Architecture

### 2.1 `ApiKey` Data Model Evolution (`apps/api_keys/models.py`)
Backward compatibility is a hard invariant: every existing `bb_studio_...` key continues working with zero behavioral drift.

| Field | Type / Change | Purpose & Contract |
|---|---|---|
| `organization` | `ForeignKey("organizations.Organization", on_delete=CASCADE)` | Non-null tenant anchor (backfilled from `workspace.organization` for existing rows). Guarantees every key belongs to one org even when `workspace` is `NULL`. |
| `workspace` | `ForeignKey("workspaces.Workspace", null=True, blank=True)` | Required when `scope_mode='single_workspace'`; `NULL` (or optional default workspace) for multi-workspace keys. |
| `scope_mode` | `CharField` choices: `single_workspace` (default), `selected_workspaces`, `all_workspaces` | Controls workspace resolution policy. Legacy callers default to `single_workspace`. |
| `workspaces` | `ManyToManyField("workspaces.Workspace", blank=True)` | Explicit workspace allowlist when `scope_mode='selected_workspaces'`. Every row is validated to share `api_key.organization_id`. |
| `account_scope` | `CharField` choices: `allowlist` (default), `workspace_only` | `allowlist` enforces `social_accounts` count `>= 1` (preserving legacy `issue_api_key` / `edit_key` rejection contracts); `workspace_only` permits `0` connected social accounts for workspace-data-only workflows while failing closed on account-scoped actions. |

### 2.2 Workspace Resolution & Live Permission Intersection
A shared `WorkspaceAccessResolver` (used by REST, MCP tools, MCP resources, and MCP prompts) enforces uniform tenant isolation:

1. **Issuer & Org Gate:**
   - Every `ApiKey` call verifies `api_key.is_active`, constant-time HMAC secret match, `api_key.issued_by` is non-null, and `OrgMembership(user=issued_by, organization=api_key.organization)` exists (if the user was removed from the org, the key immediately returns `401`).
2. **Accessible Workspaces Resolution (live at request time):**
   - **API Key (`single_workspace`):** `[api_key.workspace]` iff `issued_by` holds a live `WorkspaceMembership` in `api_key.workspace` (and workspace is not archived when filtering multi-workspace listings; single-workspace legacy auth preserves `WorkspaceMembership` existence check).
   - **API Key (`selected_workspaces`):** Active (`is_archived=False`) workspaces in `api_key.workspaces` belonging to `api_key.organization` where `issued_by` ALSO currently holds a live `WorkspaceMembership`. Removing a workspace from the M2M or removing the issuer's membership revokes access immediately.
   - **API Key (`all_workspaces`):** All active (`is_archived=False`) workspaces in `api_key.organization` where `issued_by` currently holds a live `WorkspaceMembership`. Newly created workspaces become accessible automatically iff the issuer is a member.
   - **OAuth 2.1 (`OAuthMcpActor`):** All active (`is_archived=False`) workspaces where `tok.user` currently holds a live `WorkspaceMembership`, with `last_workspace_id` (else earliest joined) as the default active workspace.
3. **Per-Request Effective Permissions:**
   - For a resolved target workspace `ws`:
     - **API Key:** `effective = set(api_key.permissions) & {k for k, v in membership.effective_permissions.items() if v}`.
       - If the issuer is a Workspace `owner` in WS-A and `viewer` in WS-B, an `all_workspaces` key with `["create_posts", "view_analytics"]` can create/edit in WS-A and can ONLY read/view analytics in WS-B.
     - **OAuth 2.1:** Live `membership.effective_permissions` in target `ws` directly (respecting `client` / `viewer` redaction of `internal_notes` and `PostComment(visibility='internal')`).
4. **Target Workspace & Ambiguity Handling:**
   - Callers can target a workspace on any workspace-scoped tool via optional `workspace_id` (UUID) or `workspace_slug` (deterministic `slugify(workspace.name)` or case-insensitive exact name; ambiguous slug collisions across accessible workspaces raise `INVALID_PARAMS` guiding to `workspace_id`), or on REST via `?workspace_id=` / `X-Workspace-Id`.
   - **Legacy / Single-Workspace Default:** When omitted, `single_workspace` keys default safely to `api_key.workspace`; OAuth callers default to their active workspace (`last_workspace_id`), preserving existing OAuth behavior.
   - **Multi-Workspace Ambiguity Guard:** For `selected_workspaces` / `all_workspaces` keys with `> 1` accessible workspace:
     - Cross-workspace tools (`list_workspaces`, `get_cross_workspace_agenda`, `search_workspace_content`) aggregate across all accessible workspaces.
     - Workspace-creating mutations (`create_board`, `create_idea`, `upload_media`, `request_media_upload`, `create_calendar_event`, etc.) and ambiguous workspace-level reads (`get_workspace_overview`, `get_calendar_agenda`, `list_queues`, `list_approval_queue`, `list_idea_groups`, `get_intelligence_status`) **reject cleanly** with `INVALID_PARAMS` and actionable guidance (`"Multiple workspaces are accessible... pass workspace_id or workspace_slug (call list_workspaces)"`).
     - Entity-addressed calls (`get_board`, `update_board`, `get_idea`, `get_post`, `update_draft`, `create_draft(social_account_id=...)`) resolve the entity strictly within `accessible_workspace_ids` (and verify `entity.workspace_id == target_ws.id` whenever `workspace_id`/`workspace_slug` is also supplied), returning `"<Resource> not found"` for out-of-scope UUIDs so foreign workspace existence is never leaked.
5. **Social Account Allowlist Preservation & 0-Account Workspaces:**
   - **API Keys:** Publishing (`create_draft`, `schedule_post`, `schedule_draft`, `cancel_post`), inbox replies/reads (`list_inbox_messages`, `create_reply_draft`, `send_reply`), and account analytics (`get_account_analytics`) strictly check `api_key.social_accounts` scoped to the target workspace.
   - **Zero-Account Workspaces & Channel-less Drafts:**
     - `promote_board_to_post` and `convert_idea_to_post` respect `api_key.social_accounts` in that workspace: when the workspace (or key) has 0 allowlisted/connected accounts, they create the draft `Post` with `0` `PlatformPost` children (never attaching un-allowlisted accounts!).
     - `_visible_posts_qs` keeps fail-closed `Post.objects.none()` when an `allowlist` key has empty `social_accounts`, while `workspace_only` keys (and OAuth callers in 0-account workspaces) can read/edit channel-less pre-production drafts (`~Exists(children)`) without exposing any account-targeted post.
6. **Audit Logging & Usage Attribution (`apps/api/middleware.py`, `apps/api/usage.py`):**
   - `record_usage` attributes `ApiKeyUsageHourly.workspace_id` to the actual resolved target workspace for that call (falling back to the key's primary/first accessible workspace for org-wide discovery calls so `uniq_usage_actor_hour_ws_action_status` never splits on SQL `NULL`).
   - Every mutating MCP tool and non-429 failure writes an `ApiKeyAuditLog` row attributed to `api_key` (for `bb_studio_...`) or `actor_user` (for OAuth).

---

## 3. Curated MCP Surface (Tools, Resources & Prompts)

### 3.1 MCP Tools Catalog (58 Tools, Spec-Compliant `annotations`)

Every tool sets explicit MCP `2025-03-26` annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`) and supports optional `workspace_id` / `workspace_slug` where workspace-scoped.

| Category | Tools | Permission Gate |
|---|---|---|
| **Workspaces & Cross-Workspace** (4) | `list_workspaces` (R), `get_workspace_overview` (R), `get_cross_workspace_agenda` (R), `search_workspace_content` (R) | Live membership; per-workspace read filtering |
| **Visual Canvas (`apps/boards`)** (12) | `list_board_templates` (R), `list_boards` (R), `get_board` (R), `create_board` (W), `update_board` (W), `delete_board` (W/D), `create_board_item` (W), `update_board_item` (W), `delete_board_item` (W/D), `create_board_edge` (W), `delete_board_edge` (W/D), `board_to_idea` (W) | Reads: membership; Writes: `create_posts` |
| **Shot Inspiration & Clipper** (3) | `search_shot_inspiration` (R, openWorld), `clip_shot_to_board` (W, openWorld), `promote_board_to_post` (W) | Search: membership; Clip/Promote: `create_posts` |
| **Ideas & Draft Editing (`apps/composer`)** (9) | `list_idea_groups` (R), `list_ideas` (R), `get_idea` (R), `create_idea` (W), `update_idea` (W), `delete_idea` (W/D), `idea_to_board` (W), `convert_idea_to_post` (W), `update_draft` (W) | Reads: membership (`internal_notes` requires `create_posts`); Writes: `create_posts` (+ `publish_directly` if re-timing scheduled post) |
| **Accounts, Posts & Publishing (v1 Upgraded)** (7) | `list_accounts` (R), `create_draft` (W), `schedule_post` (W), `schedule_draft` (W), `get_post` (R), `list_posts` (R), `cancel_post` (W) | `create_posts` (+ `publish_directly` for schedule/retime) + explicit `social_accounts` allowlist |
| **Media Library** (5) | `search_media` (R), `get_media` (R), `upload_media` (W), `request_media_upload` (W), `finalize_media_upload` (W) | Uploads: `upload_media` |
| **Calendar & Queues (`apps/calendar`)** (4) | `get_calendar_agenda` (R), `create_calendar_event` (W), `list_queues` (R), `enqueue_post` (W) | `create_calendar_event`: `create_posts`; `enqueue_post`: `create_posts` + `publish_directly` |
| **Approvals (`apps/approvals`)** (4) | `list_approval_queue` (R), `submit_post_for_review` (W), `review_post` (W), `add_post_comment` (W) | `submit`: `create_posts`; `review`: `approve_posts`; `comment`: `create_posts` or `approve_posts` (`internal` requires `create_posts`) |
| **Analytics & Inbox (v1 Upgraded)** (8) | `get_account_analytics` (R), `get_post_analytics` (R), `list_inbox_messages` (R), `get_inbox_message` (R), `create_reply_draft` (W), `update_reply_draft` (W), `discard_reply_draft` (W/D), `send_reply` (W) | `view_analytics` / `use_inbox` / `reply_from_inbox` + allowlist |
| **Intelligence (`apps/intelligence`)** (2) | `get_intelligence_status` (R), `intelligence_analyze` (W, openWorld) | Org `INTELLIGENCE_ENABLED` + active subscription + `use_intelligence` |

*(Legend: R = `readOnlyHint=true`, W = `readOnlyHint=false`, D = `destructiveHint=true`)*

### 3.2 MCP Resources & Resource Templates
- **Direct Resources (`resources/list`):**
  - `punchypea://workspaces` (`application/json`) — Live index of accessible workspaces, roles, effective permissions, and pipeline counts.
  - `punchypea://agenda/cross-workspace` (`application/json`) — 14-day cross-workspace schedule, custom events, drafts, and approval queue.
  - `punchypea://shot-providers` (`application/json`) — Configured Shot Inspiration providers and filter taxonomy.
  - Dynamic per-workspace entries (bounded for latency): `overview`, `calendar`, `intelligence`, and active root board markdown briefs.
- **Resource Templates (`resources/templates/list`):**
  - `punchypea://workspaces/{workspace_id}/overview` (`application/json`)
  - `punchypea://workspaces/{workspace_id}/boards/{board_id}` (`application/json`)
  - `punchypea://workspaces/{workspace_id}/boards/{board_id}/markdown` (`text/markdown`)
  - `punchypea://workspaces/{workspace_id}/calendar` (`application/json`)
  - `punchypea://workspaces/{workspace_id}/ideas` (`application/json`)
  - `punchypea://workspaces/{workspace_id}/intelligence` (`application/json`)

### 3.3 MCP Prompts (`prompts/list`, `prompts/get`)
1. `plan_video_from_brief` (`topic`, optional `workspace_slug`, `target_platform`) — Orchestrates workspace inspection -> `youtube_preproduction` Visual Canvas creation -> shot inspiration clipping with framing and lighting notes -> beat sheet + shot list -> optional Composer draft handoff.
2. `weekly_cross_workspace_roundup` (optional `days`, `focus`) — Produces an executive producer briefing across all accessible workspaces (upcoming calendar, pending approvals, unread inbox, analytics deltas).
3. `build_shot_moodboard` (`concept`, optional `visual_mood`, `workspace_slug`) — Builds a cinematography moodboard canvas with multi-provider frame searches, framing and lens references, lighting notes, and SVG flow edges.
4. `repurpose_top_post` (optional `post_id`, `target_platforms`, `workspace_slug`) — Audits top-performing content and adapts copy/media to target channel capability constraints (`char_limit`, `escaped_chars`, `requires_video`).
5. `triage_approvals_and_inbox` (optional `workspace_slug`) — Summarizes pending approvals and unread inbox items and stages human-reviewable reply drafts.

---

## 4. MCP & AI Studio Web UI & Verification Plan

### 4.1 MCP & AI Studio UI (`apps/api_keys/`, `templates/api_keys/`)
Upgrade **Settings -> MCP & AI Studio** (`/organizations/api-keys/`, preserving all existing `api_keys:*` URL names and behavior) using PunchyPea's Slate/Indigo/Emerald design system (`templates/layouts/settings.html`, Alpine.js, HTMX, zero inline JS handlers for strict CSP compliance):
1. **Multi-Workspace & Zero-Account Credential Issuance/Editing:**
   - Workspace Scope selector: **Single workspace**, **Selected workspaces** (multi-checkbox), or **All accessible workspaces** (dynamic).
   - Account Scope selector: **Explicit Social Account Allowlist** (grouped by workspace) or **Workspace Data Only (0 social accounts)** — allowing instant key creation for pre-production workspaces without any connected social accounts.
   - Live grantable permission intersection hints + clean badges on key rows showing scope mode (`All Workspaces`, `N Workspaces`, `Single Workspace`), account mode, and active status.
2. **OAuth 2.1 & One-Click MCP Client Config Generator:**
   - Displays live MCP Endpoint (`{MCP_PUBLIC_BASE_URL}/api/v1/mcp`), OAuth 2.1 Discovery URLs, and 1-click copyable JSON/CLI configurations for **Claude Desktop** (OAuth 2.1 native connector), **Claude Code**, **Cursor**, **Codex**, and **Antigravity** (with optional token placeholder or just-issued token pre-injection).
3. **Interactive Tool / Resource / Prompt Explorer:**
   - Searchable, category-filtered catalog of all 58 tools, resource URIs/templates, and prompts with `Read-Only` / `Write` / `Destructive` badges, expandable JSON `inputSchema`, permission tags, and copyable natural-language starter prompts.
4. **Safe Read-Only Live MCP Sandbox Tester:**
   - Org-admin-gated, CSRF-protected server-side endpoint (`POST /organizations/api-keys/sandbox/`) executing strictly `read_only=True` MCP inspection methods (`ping`, `tools/list`, `resources/list`, `resources/read`, `prompts/list`, and read-only tools like `list_workspaces`, `get_workspace_overview`, `list_boards`, `search_shot_inspiration`) scoped strictly to the logged-in user's own `WorkspaceMembership`s — never executing mutations or bypassing permissions.

### 4.2 Verification Matrix
- **Multi-Workspace RBAC & Isolation Tests:** Cross-org rejection, `selected_workspaces` allowlist boundaries, `all_workspaces` dynamic membership tracking (adding/removing workspaces/memberships mid-life), mixed-role permission intersection (`owner` in WS-A vs `viewer` in WS-B), and ambiguous multi-workspace mutation rejection.
- **0-Account & Account-Allowlist Tests:** Issuing `workspace_only` keys with 0 social accounts, operating boards/ideas/media/calendar, failing closed on publishing/inbox/account analytics, and preserving backward-compatible empty-allowlist rejections for legacy single-workspace calls.
- **Protocol & Domain Coverage Tests:** All new tools (`workspaces`, `boards`, `ideas`, `update_draft`, `calendar`, `approvals`, `intelligence`), `resources/list`, `resources/templates/list`, `resources/read`, `prompts/list`, `prompts/get`, tool annotations, and MCP & AI Studio UI + sandbox views.
- **Quality Gates:** `pytest`, `ruff check .`, `ruff format --check .`, and `mypy`.
