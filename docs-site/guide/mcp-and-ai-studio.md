# MCP & AI Studio

Connect **Claude Desktop, Claude Code, Cursor, OpenAI Codex, Antigravity**, or custom automation scripts directly to your PunchyPea studios over **MCP `2025-03-26` Streamable HTTP** (`POST /api/v1/mcp`).

Open **Organization Settings → MCP & AI Studio** (`/organizations/api-keys/`) as an Org Owner or Admin to manage keys, copy client configurations, inspect all 58 tools, and run live read-only probes.

<div class="pp-shot-grid">

![MCP & AI Studio console showing 58 MCP tools (24 read, 34 actions), 3+6 resources / 5 prompts, OAuth 2.1 DCR+PKCE endpoints, and multi-workspace API key cards](/images/desktop/mcp-studio.png)

![MCP & AI Studio rendered on mobile viewport](/images/mobile/mcp-studio-mobile.png)

</div>

## Two Authentication Modes

| Mode | Best For | Workspace Scope |
|---|---|---|
| **OAuth 2.1 + PKCE (`S256`) + DCR** *(Recommended for Interactive Clients)* | Claude Desktop (*Settings → Connectors*), Claude Code `/mcp`, Cursor, Codex, Antigravity | Dynamically spans **every active workspace** the authenticated user holds membership in, governed by their live `WorkspaceMembership` permissions. |
| **Bearer API Key (`bb_studio_...`)** | Headless scripts, CI pipelines, dedicated single-brand agents, or 0-account pre-production workspaces | Explicitly scoped to **`single_workspace`**, **`selected_workspaces`**, or dynamic **`all_workspaces`** within the organization. |

### OAuth 2.1 Discovery & Security
PunchyPea mounts a built-in OAuth 2.1 Authorization Server (`apps/oauth_server/`) enforcing **`S256`-only PKCE** (`S256OnlyOAuth2Validator`), **RFC 7591 Dynamic Client Registration** (`/oauth/register`), and discovery metadata:
- `/.well-known/oauth-authorization-server`
- `/.well-known/oauth-protected-resource` (and `/.well-known/oauth-protected-resource/api/v1/mcp`)

Access tokens expire in 1 hour (`3600s`); rotating refresh tokens last 30 days. `MCP_PUBLIC_BASE_URL` and `MCP_OAUTH_ISSUER_URL` default to `APP_URL`.

## Multi-Workspace & Zero-Account API Keys

When issuing or editing a `bb_studio_` API key (`apps/api_keys`), you configure three dimensions:

1. **Workspace Scope (`scope_mode`):**
   - **Single workspace (`single_workspace`):** Locked to one workspace (used automatically when `workspace_id` is omitted).
   - **Selected workspaces (`selected_workspaces`):** Explicit allowlist of workspaces within the organization.
   - **All accessible workspaces (`all_workspaces`):** Dynamically includes every active workspace in the org where the issuing user holds membership. Newly created workspaces become available automatically when the issuer joins them.
2. **Social Account Scope (`account_scope`):**
   - **Explicit Allowlist (`allowlist`):** Restricts publishing, inbox, and account analytics strictly to chosen `SocialAccount` rows.
   - **Workspace Data Only (`workspace_only`, `0` social accounts):** Lets you issue an agent key for a workspace with **zero connected social channels** so AI assistants can build **Visual Canvas boards, Shot Inspiration moodboards, Ideas, Media assets, and Calendar milestones** before channels are connected (failing closed on publishing/inbox/account calls).
3. **Live RBAC Intersection (`WorkspaceAccessResolver`):**
   - On every tool, resource, or REST call, PunchyPea intersects `api_key.permissions` with the issuer's live `WorkspaceMembership.effective_permissions` in that target workspace.
   - If an `all_workspaces` key holds `["create_posts", "view_analytics"]` and the issuer is an **Owner** in Workspace A and a **Viewer** in Workspace B, the key can draft boards/posts in Workspace A and is automatically restricted to read-only analytics in Workspace B.
   - **Ambiguity Guard:** When a key has access to `> 1` workspace, cross-workspace discovery calls (`list_workspaces`, `get_cross_workspace_agenda`, `search_workspace_content`) aggregate across all workspaces, whereas workspace-creating calls (`create_board`, `create_idea`, `upload_media`, `create_calendar_event`) require `workspace_id` or `workspace_slug` so an agent never writes to the wrong client brand by accident.

## 1-Click Client Configs

Switch to the **1-Click Client Configs** tab inside **MCP & AI Studio** and toggle between **OAuth 2.1 (Recommended)** and **API Key Bearer** to copy verified snippets (`static/api_keys/mcp_studio.js`):

### Claude Desktop
- **OAuth 2.1 (Native Connector):** Open **Settings → Connectors → Add custom connector** and paste `{APP_URL}/api/v1/mcp`. Sign in via PKCE + DCR with no static token needed.
- **API Key (`claude_desktop_config.json`):**
```json
{
  "mcpServers": {
    "punchypea": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "https://your-studio.example.com/api/v1/mcp",
        "--header",
        "Authorization: Bearer bb_studio_YOUR_API_KEY"
      ]
    }
  }
}
```

### Claude Code CLI
```bash
# OAuth 2.1 (run /mcp inside Claude Code to sign in)
claude mcp add --transport http punchypea https://your-studio.example.com/api/v1/mcp

# Scoped API Key
claude mcp add --transport http punchypea https://your-studio.example.com/api/v1/mcp \
  --header "Authorization: Bearer bb_studio_YOUR_API_KEY"
```

### Cursor (`.cursor/mcp.json`)
```json
{
  "mcpServers": {
    "punchypea": {
      "url": "https://your-studio.example.com/api/v1/mcp",
      "headers": {
        "Authorization": "Bearer bb_studio_YOUR_API_KEY"
      }
    }
  }
}
```
*(Omit `"headers"` to connect via Cursor's OAuth 2.1 prompt.)*

### OpenAI Codex (`~/.codex/config.toml`)
```toml
[mcp_servers.punchypea]
url = "https://your-studio.example.com/api/v1/mcp"
bearer_token_env_var = "PUNCHYPEA_API_KEY"
```

### Antigravity (`mcp_config.json`)
```json
{
  "mcpServers": {
    "punchypea": {
      "serverUrl": "https://your-studio.example.com/api/v1/mcp",
      "headers": {
        "Authorization": "Bearer bb_studio_YOUR_API_KEY"
      }
    }
  }
}
```

## Tools Explorer (58 Tools, 3+6 Resources, 5 Prompts)

Open the **Tools, Resources & Prompts (58)** tab to filter all **58 tools** (`24` read-only + `34` actions) by category or access level, view MCP `2025-03-26` annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`), inspect full JSON input schemas, and copy resource URIs or built-in workflow prompts.

![Interactive MCP Explorer showing searchable tools, Read/Write badges, JSON input schema inspector, Resources, and 5 Workflow Prompts](/images/desktop/mcp-explorer.png)

- **3 Static Resources & 6 URI Templates (`punchypea://`):** Includes `punchypea://workspaces`, `punchypea://agenda/cross-workspace`, `punchypea://shot-providers`, plus live JSON and Markdown board digests (`punchypea://workspaces/{workspace_id}/boards/{board_id}/markdown`).
- **5 Built-In Workflow Prompts:** `plan_video_from_brief`, `weekly_cross_workspace_roundup`, `build_shot_moodboard`, `repurpose_top_post`, and `triage_approvals_and_inbox`.

See the complete schema & tool table in [REST API & MCP Reference](/technical/api-and-mcp-reference).

## Live Read-Only Sandbox

Inside the **Live Read-Only Sandbox** tab (`POST /organizations/api-keys/sandbox/`), Org Owners and Admins can test read-only MCP methods (`ping`, `tools/list`, `resources/list`, `resources/read`, `prompts/list`) and safe read-only tools (`list_workspaces`, `get_workspace_overview`, `list_boards`, `search_shot_inspiration`) directly against their live session memberships, without mutating any studio data or minting external tokens.
