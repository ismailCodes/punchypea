# Architecture & Contributing

PunchyPea is built on a modular Django 5.1 monolith paired with HTMX, Alpine.js, Tailwind CSS v4, and a two-thread PostgreSQL background worker—designed for low operational overhead and straightforward contributions.

## Application Architecture

```text
punchypea/
├── config/
│   ├── brand.py                  # Centralized brand name, tagline, support email, AGPL source link
│   ├── urls.py                   # Root router, /api/v1/, /oauth/, .well-known/, serve_ranged /media/
│   └── settings/
│       ├── base.py               # Shared Django, CSP, OAuth 2.1, media, publisher & gate config
│       ├── development.py        # Local dev overrides
│       ├── production.py         # HSTS, SSL redirect, secure cookies, structured logging
│       └── test.py               # Fast pytest settings
├── apps/
│   ├── accounts/                 # Custom User model, django-allauth, login rate limits
│   ├── organizations/ & workspaces/  # Tenant hierarchy
│   ├── members/                  # 6 built-in roles, 13 permissions, CustomRole, Invitations, RBACMiddleware
│   ├── boards/                   # 2D Visual Canvas, Shot Inspiration providers, Shot Clipper + Pillow palette
│   ├── composer/                 # Ideas Kanban, Idea Reader, IDEA_GATE_*, Multi-platform Post Composer
│   ├── calendar/                 # Month/Week/Day/List views, PostingSlots, Queues, CustomCalendarEvent
│   ├── youtube_sync/             # Read-only sync_youtube_schedule mirroring YouTube publishAt
│   ├── publisher/                # PublishEngine, run_studio_worker, confirm_pending_publishes
│   ├── approvals/ & client_portal/   # Approval workflows, version diffs, comments, 30-day MagicLinkToken
│   ├── inbox/                    # Unified Social Inbox, SLA rules, SavedReplies, webhooks & backfill
│   ├── analytics/                # Native platform snapshots & YouTubePeriodReport
│   ├── media_library/            # Folders, quotas, FFmpeg thumbnails & make_previews 720p transcodes
│   ├── api_keys/ & api/ & mcp/ & oauth_server/  # Agent API, MCP 2025-03-26, OAuth 2.1 PKCE + DCR
│   ├── credentials/              # EncryptedTextField storage for per-org platform credentials
│   └── intelligence/             # Optional opt-in integration (hidden when env vars unset)
├── providers/                    # 13 official platform connectors (providers/__init__.py)
├── templates/ & static/          # CSP-strict Django templates + static JS (zero inline event handlers)
├── theme/                        # Tailwind CSS v4 + self-hosted General Sans fonts
└── docs-site/                    # Open-source VitePress documentation site
```

### Frontend & Strict CSP Design
- **HTMX + Alpine.js + Tailwind CSS v4:** Templates render server-side HTML fragments (`django_htmx`) with lightweight Alpine.js components and CSS variables (`--brand-*`, `--primary`, `--surface-0`, `--border`) inside `theme/static_src/src/styles.css`.
- **Self-Hosted General Sans:** Font files live directly in `theme/static/fonts/` with zero external Google Fonts requests, satisfying strict `CSP_FONT_SRC = ("'self'",)` policies.
- **No Inline JS Handlers:** Interactive subsystems (`static/boards/canvas.js`, `static/api_keys/mcp_studio.js`) initialize via `json_script` blocks and delegated event listeners under `django-csp`.

---

## Local Development Setup (Without Docker)

Prerequisites: **Python 3.12+**, **Node.js 20+**, and **FFmpeg**.

```bash
git clone https://github.com/ismailCodes/punchypea.git
cd punchypea
cp .env.example .env
# In .env, switch database to SQLite for fast local development:
# DATABASE_URL=sqlite:///db.sqlite3

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cd theme/static_src && npm install && cd ../..
python manage.py migrate
python manage.py createsuperuser
```

Run the three processes in separate terminals (or check `Makefile` targets):
1. `cd theme/static_src && npm run start` (Tailwind watcher)
2. `python manage.py runserver` (Web server at `http://localhost:8000`)
3. `python manage.py run_studio_worker` (Background publisher & maintenance worker)

---

## Testing, Linting & Type Checking

CI enforces `pytest`, `ruff`, `mypy`, and `gitleaks` on every pull request (`pyproject.toml`, `.pre-commit-config.yaml`).

```bash
# Install pre-commit hooks once
pip install pre-commit
pre-commit install
pre-commit install --hook-type pre-push

# Run the full test suite (uses config.settings.test)
pytest
pytest --cov=apps --cov-report=term-missing

# Lint, format check, and strict Django type-checking
ruff check .
ruff format --check .
mypy apps/ config/ providers/ tests/ --ignore-missing-imports
```

Never commit secrets or real API tokens (`gitleaks` runs automatically via pre-commit). Keep placeholders in `.env.example`.

---

## Essential Operator Management Commands

| Command | Purpose |
|---|---|
| `python manage.py run_studio_worker` | Start the two-thread production worker (`--duration 3600` optional for periodic recycling on Heroku). |
| `python manage.py sync_youtube_schedule` | Read-only batch check (`50` IDs/call) mirroring YouTube `privacyStatus` and `publishAt` onto calendar/queue rows. |
| `python manage.py make_previews` | Transcode pending-review videos to `720p` (`~2 Mbps`) H.264/AAC proxies and prune finished reviews. |
| `python manage.py backfill_inbox --days 30 --platform facebook` | Recover historical inbox comments/messages missed while webhooks were offline. |
| `python manage.py diagnose_facebook --account-id <uuid>` | Inspect Meta granted scopes, active webhook fields, and Page subscription (`--subscribe` to repair). |
| `python manage.py diagnose_instagram_messages --account-id <uuid> --refresh-scopes` | Verify Instagram DM scopes (`instagram_manage_messages`, `pages_manage_metadata`). |
| `python manage.py subscribe_webhooks --platform instagram --retry-failed` | Re-attempt webhook subscription on connected accounts. |

---

## White-Labeling & GNU AGPL-3.0 Section 13 Compliance

- **Centralized Rebranding:** Customize `APP_BRAND_NAME`, `APP_BRAND_TAGLINE`, `APP_SUPPORT_EMAIL`, `APP_SOURCE_URL`, and `APP_MCP_SERVER_NAME` via environment variables or defaults in `config/brand.py`, and adjust palette tokens inside `theme/static_src/src/styles.css`.
- **GNU AGPL-3.0 Obligations:** PunchyPea is licensed under **GNU AGPL-3.0** (`LICENSE`), built as a community fork of BrightBean Studio.
  - Free to self-host internally for creators, teams, or multi-client agencies with zero per-seat fees.
  - Under **AGPL-3.0 Section 13**, if you modify PunchyPea and expose it over a network to external users (including clients or SaaS customers), you must keep prominent notice & source-link attribution (`BRAND_SOURCE_URL` / footer `Source` link) and provide the complete corresponding modified source code under GNU AGPL-3.0.
