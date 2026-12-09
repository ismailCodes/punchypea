# Workspaces & Roles

PunchyPea uses a two-tier tenant hierarchy where **Organizations** contain one or more **Workspaces**, paired with fine-grained role-based access control (RBAC) across both web sessions and API/MCP credentials.

## Organizations vs. Workspaces

| Scope | What Lives Here | Typical Use |
|---|---|---|
| **Organization** | Members & invitations, Custom Roles, Organization-wide Media Library folders, Platform API Credentials (`/admin/`), **MCP & AI Studio** keys (`/organizations/api-keys/`), and **All Calendars** cross-workspace schedule. | Your agency, production company, or creator studio network. |
| **Workspace** | Connected social accounts, Visual Canvas boards, Shot Inspiration library, Ideas Kanban board, Drafts & Posts, Queues & Posting Slots, Workspace Media folders, Approval workflow mode, Client Portal magic links, Unified Inbox, and Analytics. | One brand, YouTube channel, podcast, or client account. |

You can switch between workspaces at any time using the workspace switcher at the top left of the sidebar, or open **All Calendars** inside Organization Settings to view scheduled posts across every workspace in your org color-coded by workspace.

::: tip Workspaces Work Without Connected Channels
You do not need to connect social accounts before using a workspace. Visual Canvas boards, Shot Inspiration clipping, Ideas Kanban, Media Library storage, custom calendar milestones, and `workspace_only` MCP API keys all work on workspaces with `0` connected social profiles.
:::

## Organization Roles

Organization-level actions use three built-in `OrgMembership.OrgRole` tiers (`apps/members/models.py`):

| Org Role | `manage_intelligence_billing` | `use_intelligence` | `manage_api_keys` |
|---|:---:|:---:|:---:|
| **Owner** (`owner`) | ✓ | ✓ | ✓ |
| **Admin** (`admin`) | ✓ | ✓ | ✓ |
| **Member** (`member`) | - | ✓ | - |

Only organization **Owners** and **Admins** can open **Settings → MCP & AI Studio** to issue, edit, or revoke `bb_studio_` Agent API keys or execute probes in the Live Read-Only Sandbox.

## Workspace Roles (6 Built-in + Custom Roles)

Every user invited to a workspace receives either one of the **6 built-in roles** (`WorkspaceMembership.WorkspaceRole`) or an organization-level **Custom Role** (`CustomRole`) toggling any combination of the **13 permission keys**.

### Complete 13-Key Permission Matrix

Exact mappings defined in `BUILTIN_ROLE_PERMISSIONS` (`apps/members/models.py`):

| Permission Key | What It Gates | `owner` | `manager` | `editor` | `contributor` | `client` | `viewer` |
|---|---|:---:|:---:|:---:|:---:|:---:|:---:|
| `create_posts` | Create/edit drafts, Ideas, Visual Canvas boards/cards/edges, Shot clips, custom calendar events, submit for review | ✓ | ✓ | ✓ | ✓ | - | - |
| `edit_others_posts` | Modify drafts and posts authored by other teammates | ✓ | ✓ | ✓ | - | - | - |
| `approve_posts` | Approve, request changes, reject, put on hold, or resume posts in review | ✓ | ✓ | - | - | ✓ | - |
| `publish_directly` | Schedule posts, publish immediately, re-time scheduled posts, enqueue to recurring queues | ✓ | ✓ | - | - | - | - |
| `manage_social_accounts` | Connect, reconnect, or disconnect social channels | ✓ | ✓ | - | - | - | - |
| `view_analytics` | View Analytics dashboard, post drawer metrics, and native YouTube reports | ✓ | ✓ | ✓ | - | ✓ | ✓ |
| `use_inbox` | Read unified social inbox threads, internal notes, and draft replies | ✓ | ✓ | ✓ | - | - | - |
| `reply_from_inbox` | Send replies to connected platforms from the inbox or MCP | ✓ | ✓ | ✓ | - | - | - |
| `manage_workspace_settings` | Update workspace metadata, approval modes, queues, posting slots, and client settings | ✓ | - | - | - | - | - |
| `upload_media` | Upload images/videos to the Media Library and Unsplash imports | ✓ | ✓ | ✓ | ✓ | - | - |
| `edit_media` | Rename, crop/rotate, move, and tag Media Library assets | ✓ | ✓ | ✓ | ✓ | - | - |
| `delete_media` | Permanently delete Media Library assets | ✓ | ✓ | ✓ | - | - | - |
| `manage_media` | Manage shared folders, storage settings, and organization media rules | ✓ | ✓ | - | - | - | - |

### Custom Roles & Redaction Rules

- **Custom Roles:** Organization Owners/Admins can define named `CustomRole` profiles in team settings by toggling any subset of the 13 keys above and assigning that custom role per workspace membership.
- **Client & Viewer Redaction:** Members in `client` or `viewer` roles (as well as MCP OAuth 2.1 callers acting in those roles) **never see internal team notes** (`internal_notes` on posts/ideas) or **internal approval comments** (`PostComment.visibility = "internal"`).
- **Live MCP Intersection:** When an API key acts on a workspace, PunchyPea intersects the key's granted `permissions` with the issuing user's live `WorkspaceMembership.effective_permissions` on every request. Downgrading a member from `editor` to `viewer` restricts their API keys immediately without waiting for token rotation.

## Invitations & Sign-Up Modes

- **Workspace Invitations:** Sent from **Settings → Team Members** (`Invitation` model) with pre-assigned `org_role` and per-workspace roles (`[{"workspace_id": "...", "role": "..."}]`).
- **Cooldown & Abuse Guards:** Built-in resend cooldown (`INVITE_RESEND_COOLDOWN_SECONDS=300`), per-invite send cap (`INVITE_MAX_SENDS=3`), and per-org daily limit (`INVITE_MAX_PER_ORG_PER_DAY=25`) protect SMTP reputation.
- **Deployment Sign-Up Gate (`SIGNUP_MODE`):** Self-hosted instances exposed to the internet for OAuth callbacks should typically set `SIGNUP_MODE=invite` or `SIGNUP_MODE=closed` in `.env` so random visitors cannot self-register. See [Environment Reference](/technical/environment-reference).
