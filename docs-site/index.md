---
layout: home

hero:
  name: PunchyPea
  text: From shot moodboard to scheduled post—self-hosted, AI-wired, and yours.
  tagline: Open-source pre-production Visual Canvas, Ideas Kanban, 11-platform direct API publishing, HTTP 206 video approvals, and a 58-tool MCP 2025-03-26 studio under GNU AGPL-3.0.
  image:
    src: /logo.svg
    alt: PunchyPea Studio mark
  actions:
    - theme: brand
      text: Read the Guide
      link: /guide/
    - theme: alt
      text: Visual Canvas
      link: /guide/visual-canvas
    - theme: alt
      text: MCP & AI Studio
      link: /guide/mcp-and-ai-studio
    - theme: alt
      text: Self-Host with Docker
      link: /technical/docker-quickstart

features:
  - title: Visual Canvas & Shot Studio
    details: 2D pan-and-zoom dot-grid boards (0.35x–1.8x), 8 card primitives, nested sub-boards, SVG flow connectors, 4 cinematography providers, and 1-click Shot Clipper into your Media Library.
    link: /guide/visual-canvas
    linkText: Explore Visual Canvas
  - title: Multi-Workspace MCP & AI Studio
    details: Streamable HTTP MCP 2025-03-26 endpoint (/api/v1/mcp) with 58 annotated tools, 3+6 resources, 5 prompts, OAuth 2.1 PKCE + DCR, and 1-click configs for Claude, Cursor, Codex, and Antigravity.
    link: /guide/mcp-and-ai-studio
    linkText: Configure MCP Agents
  - title: Ideas Kanban & Column Gate
    details: Organize hooks in Kanban columns, read long briefs distraction-free in the standalone Idea Reader, and enforce optional readiness gates (IDEA_GATE_*) before cards enter production.
    link: /guide/ideas-and-reader
    linkText: Plan Ideas & Briefs
  - title: 11 Platforms, 13 Direct Connectors
    details: Publish straight to official APIs (Facebook, Instagram Login + Graph, LinkedIn Personal + Company, TikTok, YouTube, Pinterest, Threads, Bluesky, GBP, Mastodon, DEV.to) with zero per-channel fees.
    link: /guide/composer-and-media
    linkText: Open Composer & Media
  - title: Calendar, Approvals & Client Portal
    details: Visual Month/Week/Day/List scheduling with L/S/P badges, YouTube publishAt sync, 720p review transcodes, HTTP 206 byte-range scrubbing, and 30-day passwordless Magic-Link approvals.
    link: /guide/inbox-and-approvals
    linkText: Review Inbox & Approvals
  - title: Docker Compose Self-Hosting
    details: Python 3.12, Django 5.1, PostgreSQL 16, FFmpeg, Gunicorn, and Caddy auto-HTTPS—plus a 2-thread DB-backed worker (run_studio_worker) that runs without Redis.
    link: /technical/docker-quickstart
    linkText: Deploy Your Instance
---

<div class="pp-pill-strip">
  <span class="pp-pill pp-pill--dark">GNU AGPL-3.0</span>
  <span class="pp-pill pp-pill--green">58 MCP Tools · OAuth 2.1 + PKCE</span>
  <span class="pp-pill">11 Social Platforms · 13 Connectors</span>
  <span class="pp-pill">Zero Per-Seat or Per-Channel Fees</span>
  <a class="pp-pill" href="https://punchypea.doublebr.me" target="_blank" rel="noopener">Live Website ↗</a>
</div>

## Two Entry Tracks

Pick the path that fits what you are doing today:

| If you are... | Start here |
|---|---|
| **Planning videos, shoots, and social schedules** | Start with [How PunchyPea Works](/guide/), then jump into [Visual Canvas & Shot Studio](/guide/visual-canvas) and [Ideas Board & Reader](/guide/ideas-and-reader). |
| **Managing client teams, reviews, and community replies** | Set up [Workspaces & Roles](/guide/workspaces-and-roles) and [Inbox & Client Approvals](/guide/inbox-and-approvals) for 30-day passwordless sign-off. |
| **Wiring Claude Desktop, Claude Code, Cursor, Codex, or Antigravity** | Open [MCP & AI Studio](/guide/mcp-and-ai-studio) for OAuth 2.1 + scoped `bb_studio_` keys, or inspect the [REST API & MCP Reference](/technical/api-and-mcp-reference). |
| **Deploying PunchyPea on your own server** | Check [System Requirements](/technical/requirements), follow [Docker Compose Quickstart](/technical/docker-quickstart), and register [Platform OAuth Apps](/technical/providers-oauth). |

## Studio Preview

<div class="pp-shot-grid--equal pp-shot-grid">

![PunchyPea Visual Canvas with columns, nested sub-board portal, SVG connectors, and clipped shot reference cards](/images/desktop/canvas-board.png)

![PunchyPea MCP & AI Studio showing 58 tools, 3+6 resources, 5 prompts, and OAuth 2.1 endpoints](/images/desktop/mcp-studio.png)

</div>

<p class="pp-shot-caption">Left: Visual Canvas pre-production board with nested sub-boards and clipped shot references saved with framing, lighting, lens, and set notes. Right: Multi-Workspace MCP &amp; AI Studio console.</p>
