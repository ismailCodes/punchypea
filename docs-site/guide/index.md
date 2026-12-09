# How PunchyPea Works

PunchyPea is an open-source (`GNU AGPL-3.0`), self-hosted studio that connects **pre-production planning**, **multi-platform publishing**, **client video sign-off**, **analytics & inbox triage**, and **AI agent tooling** inside one Django 5.1 + PostgreSQL application.

Unlike cloud social schedulers that bill per seat or per social profile—and unlike standalone moodboard apps that leave scripts and frame references disconnected from your publishing queue—PunchyPea keeps every artifact in one workspace with zero per-seat or per-channel pricing.

## The End-to-End Pipeline in 60 Seconds

Every production inside PunchyPea moves cleanly across connected stages:

```text
Shot Inspiration (Open Deck / FilmGrab / ShotDeck / Unsplash)
   └─► 1-Click Shot Clipper (Media Library + framing/lighting/lens notes)
         └─► Visual Canvas (2D dot-grid boards, columns, beat sheets, SVG arrows)
               ▲   │
  Open Canvas  │   ▼  Promote to Post / Board to Idea
         Ideas Kanban + Standalone Idea Reader (optional IDEA_GATE_* gate)
               └─► Multi-Platform Composer (11 platforms / 13 connectors)
                     └─► Approvals & 30-Day Client Portal (720p proxy + HTTP 206)
                           └─► Visual Calendar + YouTube Schedule Sync
                                 └─► Native Analytics (7/30/90D) + Unified Inbox
```

Every stage in that flow is also addressable by external AI assistants over [MCP & AI Studio](/guide/mcp-and-ai-studio) (`POST /api/v1/mcp`) or via the [REST API](/technical/api-and-mcp-reference) (`/api/v1/`).

## Core Building Blocks

### 1. Organizations & Workspaces
- **Organizations** hold your billing/admin boundary, team invitations, custom RBAC roles, shared media folders, and API keys.
- **Workspaces** hold separate brands, creator channels, or client retainers—each with its own Visual Canvas boards, Ideas board, connected social accounts, calendar queues, approval workflow mode, and inbox SLA rules.
- Even a workspace with **0 connected social accounts** is immediately usable for Visual Canvas pre-production, Ideas Kanban planning, Media Library organization, custom calendar milestones, and scoped MCP agent automation.

### 2. Built for Creators, Agencies, and Self-Hosters
- **Creators & video producers:** Pair a Milanote-style spatial **Visual Canvas** with cinematography **Shot Inspiration** and the **1-Click Shot Clipper** (saving reference stills with framing, lighting, lens, and set notes into your Media Library), then promote approved cuts directly into the Composer and track YouTube `publishAt` dates with `sync_youtube_schedule`.
- **Boutique agencies:** Govern teams across **6 built-in roles** and **13 granular permissions**, route drafts through **Internal + Client** approval stages, stream **720p review proxies** over `HTTP 206`, and send **30-day passwordless magic links** to external reviewers.
- **AI-first teams:** Connect **Claude Desktop** via native **OAuth 2.1 + PKCE**, or generate scoped `bb_studio_` keys for **Claude Code, Cursor, Codex, and Antigravity** spanning one, selected, or all accessible workspaces across **58 tools**.

### 3. Honest Self-Hosting Trade-Off
Because PunchyPea talks directly to first-party APIs (Meta, Google, TikTok, LinkedIn, Pinterest, Bluesky, Mastodon, DEV.to) instead of routing through a third-party SaaS aggregator, **you configure your own developer app credentials** in `.env` or Django Admin during initial setup. In return, you own your database, media storage, OAuth tokens (encrypted at rest), and publishing pipeline with zero recurring SaaS tax.

## Desktop & Mobile Experience

Every core studio surface—including the Kanban Ideas board, 2D Visual Canvas, Visual Calendar, Analytics, Social Inbox, Client Portal, and MCP Studio—adapts cleanly between desktop (`1440px+`) and mobile (`390px`) viewports.

<div class="pp-shot-grid">

![PunchyPea Ideas Kanban board showing columns, tags, and Open Canvas shortcuts](/images/desktop/ideas-board.png)

![PunchyPea Ideas Kanban board on a 390px mobile screen](/images/mobile/ideas-mobile.png)

</div>

## Next Steps

- [Workspaces & Roles](/guide/workspaces-and-roles) — Set up organizations, workspaces, built-in/custom roles, and permissions.
- [Visual Canvas & Shot Studio](/guide/visual-canvas) — Build your first pre-production moodboard and clip shot references with camera and lighting notes.
- [Docker Compose Quickstart](/technical/docker-quickstart) — Boot the full stack locally or on a VPS in minutes.
