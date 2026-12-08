# Environment Variables Reference

All configuration lives in `.env` (copied from `.env.example`) and is parsed in `config/settings/base.py` and `config/brand.py`.

## Core & Security

| Variable | Default | Description |
|---|---|---|
| `SECRET_KEY` | *(required)* | Django cryptographic secret key (`50+` random chars in prod). |
| `ENCRYPTION_KEY_SALT` | *(required)* | Salt for encrypting platform OAuth tokens and credentials at rest via `EncryptedTextField`. |
| `DEBUG` | `False` (`true` in `.env.example`) | Enable debug mode in local dev only; never `true` in production. |
| `ALLOWED_HOSTS` | `[]` | Comma-separated hostnames, e.g. `studio.yourdomain.com`. |
| `APP_URL` | `http://localhost:8000` | Canonical public URL (`https://...`) used for OAuth callbacks, webhooks, and invite links. |
| `DATABASE_URL` | `postgres://postgres:postgres@localhost:5432/brightbean` | PostgreSQL connection URL (or `sqlite:///db.sqlite3` for local Docker-free dev). |
| `DJANGO_SETTINGS_MODULE` | `config.settings.development` (`manage.py`) / `production` (`wsgi.py`) | Override explicitly only when targeting non-default settings. |
| `SIGNUP_MODE` | `open` | `open`, `invite`, or `closed`. Unrecognized values halt startup cleanly. |
| `CUSTOM_SIGNUP_URL` | `""` | Custom marketing/waitlist URL (`https://...` or `/path`). Redirects disallowed signups when `SIGNUP_MODE!=open`. |
| `BB_TRUSTED_PROXIES` | `""` | Comma-separated trusted proxy IPs for `X-Forwarded-For` IP resolution in rate-limiting & audit logs. |

## Branding & AGPL Attribution (`config/brand.py`)

| Variable | Default | Description |
|---|---|---|
| `APP_BRAND_NAME` | `PunchyPea` | Application display name across templates, emails, and OAuth screens. |
| `APP_BRAND_SHORT_NAME` | `APP_BRAND_NAME` | Short brand label. |
| `APP_BRAND_SLUG` | `punchypea` | Slug and default MCP server identifier. |
| `APP_BRAND_TAGLINE` | `Open-source social media scheduling, approvals, and inbox studio.` | Meta tagline. |
| `APP_SOURCE_URL` | `https://github.com/ismailCodes/punchypea` | AGPL-3.0 Section 13 source link shown in UI footers. |
| `APP_SUPPORT_EMAIL` | `support@punchypea.example` | Displayed support contact address. |
| `APP_SECURITY_EMAIL` | `security@punchypea.example` | Security contact email. |
| `APP_TERMS_URL` / `APP_PRIVACY_URL` / `APP_REVIEW_URL` | `""` | Optional legal/review footer links. |
| `APP_MCP_SERVER_NAME` | `APP_BRAND_SLUG` | Server name advertised in MCP `initialize`. |

## Storage & Media Library

| Variable | Default | Description |
|---|---|---|
| `STORAGE_BACKEND` | `local` | `local` or `s3` (AWS S3 / Cloudflare R2). |
| `MEDIA_ROOT` | `/app/media` | Filesystem root in `local` mode. |
| `SERVE_MEDIA` | `true` | Serves `PUBLIC_MEDIA_PREFIXES` (`media_library/`, `avatars/`, `workspaces/icons/`) at `/media/` with `serve_ranged` HTTP `206` support. Forced `false` when `s3`. |
| `CADDY_MEDIA_ROOT` | `/app/media` | Used by `Caddyfile`. Switch to `/var/empty` when moving from `local` to `s3`. |
| `APP_DOMAIN` | `localhost` | Domain matched by `Caddyfile` for automatic TLS. |
| `S3_ENDPOINT_URL` | `""` | S3-compatible endpoint (e.g., Cloudflare R2 endpoint). |
| `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` | `""` | Object storage credentials. |
| `S3_BUCKET_NAME` | `""` | Target bucket name. |
| `S3_CUSTOM_DOMAIN` / `S3_REGION_NAME` | `""` / `auto` | Optional custom CDN domain & region. |
| `AWS_S3_MAX_MEMORY_SIZE` | `2097152` (2 MB) | Spools reads larger than 2 MB to disk so large video reads never spike worker RAM. |
| `MEDIA_LIBRARY_MAX_VIDEO_SIZE` | `1073741824` (1 GB) | Max upload size for video files in bytes. |
| `STORAGE_QUOTA_ENABLED` | `true` | Enforce per-org storage quotas (`5 GB` default fallback). |

## Email, Invitations & Login Auth

| Variable | Default | Description |
|---|---|---|
| `EMAIL_BACKEND_TYPE` | `smtp` | `smtp` or `console`. |
| `EMAIL_HOST` / `EMAIL_PORT` / `EMAIL_USE_TLS` | `localhost` / `587` / `true` | Outbound SMTP connection settings. |
| `EMAIL_HOST_USER` / `EMAIL_HOST_PASSWORD` | `""` | SMTP credentials. |
| `DEFAULT_FROM_EMAIL` | `noreply@localhost` | Sender address for invites, password resets, and magic links. |
| `EMAIL_SENDING_ENABLED` | `true` | Kill switch for outbound email wrapper (`BudgetedEmailBackend`). |
| `EMAIL_DAILY_SEND_LIMIT` | `2000` | Global daily outbound email budget (`0` sends nothing, `< 0` unlimited). |
| `EMAIL_RECIPIENT_HOURLY_LIMIT` / `EMAIL_RECIPIENT_DAILY_LIMIT` | `6` / `20` | Per-recipient rate caps. |
| `INVITE_RESEND_COOLDOWN_SECONDS` / `INVITE_MAX_SENDS` / `INVITE_MAX_PER_ORG_PER_DAY` | `300` / `3` / `25` | Invitation abuse protections. |
| `GOOGLE_AUTH_CLIENT_ID` / `GOOGLE_AUTH_CLIENT_SECRET` | `""` | User login/signup via Google OAuth (separate from publishing credentials). |

## Platform OAuth, Webhooks & Integrations

| Variable | Default | Description |
|---|---|---|
| `PLATFORM_FACEBOOK_APP_ID` / `SECRET` | `""` | Meta Business App ID/Secret shared by Facebook & Instagram (via Facebook Login). |
| `PLATFORM_FACEBOOK_CONFIG_ID` | `""` | Optional Facebook Login for Business configuration ID. |
| `PLATFORM_INSTAGRAM_FACEBOOK_DM_SCOPES_ENABLED` | `true` | Requests `instagram_manage_messages` during Facebook-login IG onboarding. |
| `PLATFORM_FACEBOOK_HUMAN_AGENT_ENABLED` | `false` | Enable only after Meta approves Human Agent 7-day support access. |
| `PLATFORM_INSTAGRAM_APP_ID` / `SECRET` | `""` | Separate Instagram Login credentials for Instagram (Direct). |
| `PLATFORM_INSTAGRAM_HUMAN_AGENT_ENABLED` | `false` | Enable only after Meta Human Agent approval for IG Direct. |
| `PLATFORM_THREADS_APP_ID` / `SECRET` | `""` | Dedicated Threads App ID/Secret from Meta App Settings → Basic (distinct from FB App ID). |
| `PLATFORM_LINKEDIN_PERSONAL_CLIENT_ID` / `SECRET` | `""` | Path A personal LinkedIn app (OIDC + Share). |
| `PLATFORM_LINKEDIN_COMPANY_CLIENT_ID` / `SECRET` | `""` | Path B Company Management API app (auto-reused for Personal if Personal vars unset). |
| `PLATFORM_LINKEDIN_CLIENT_ID` / `SECRET` | `""` | Legacy shared LinkedIn fallback (assumed CM-approved). |
| `PLATFORM_TIKTOK_CLIENT_KEY` / `SECRET` | `""` | TikTok Login Kit + Content Posting API credentials. |
| `PLATFORM_GOOGLE_CLIENT_ID` / `SECRET` | `""` | Google Cloud OAuth Client ID/Secret shared by YouTube & Google Business Profile. |
| `PLATFORM_PINTEREST_APP_ID` / `SECRET` | `""` | Pinterest app credentials. |
| `FACEBOOK_WEBHOOK_VERIFY_TOKEN` | `""` | Verification string for `/webhooks/facebook/`. |
| `INSTAGRAM_LOGIN_WEBHOOK_VERIFY_TOKEN` | `""` | Verification string for `/webhooks/instagram_login/`. |
| `YOUTUBE_WEBHOOK_SECRET` | `""` | Secret for YouTube webhook validation. |
| `UNSPLASH_ACCESS_KEY` | `""` | Optional stock-photo search key used in Composer, Media Library, and Shot Inspiration. |

## Publishing, Inbox, YouTube & Kanban Gate

| Variable | Default | Description |
|---|---|---|
| `PUBLISHER_FIRST_COMMENT_DELAY` / `MAX_RETRIES` | `120` / `3` | Delay (seconds) and retry ceiling for scheduled first comments. |
| `PUBLISHER_STALE_PUBLISHING_TIMEOUT` | `900` | Seconds before an abandoned mid-publish job fails visibly. |
| `PUBLISHER_PUBLISH_CONFIRM_TIMEOUT` | `1800` | Seconds allowed for async platform processing (e.g., TikTok). |
| `PUBLISHER_UNCONFIRMED_TIMEOUT` | `21600` | Max retry window (6h) to confirm uncertain uploads. |
| `PUBLISHER_MAX_CONCURRENT_PUBLISHES` | `10` | Max due rows queried per worker tick. |
| `PUBLISHER_MAX_CONCURRENT_POSTS` | `4` | Concurrent post publish threads (DB connection budget). |
| `PUBLISHER_MAX_CONCURRENT_PLATFORM_PUBLISHES` | `6` | Concurrent platform dispatch threads (DB connection budget). |
| `INBOX_YOUTUBE_MIN_POLL_SECONDS` | `1800` | Per-channel YouTube comment polling floor (`30` min) to preserve daily quota. |
| `INBOX_DEEP_SWEEP_SECONDS` | `604800` (7 days) | Full comment history sweep interval. |
| `YOUTUBE_DEFAULT_CATEGORY_ID` | `22` | Default YouTube video category (`People & Blogs`). |
| `YOUTUBE_COMPLIANCE_ENFORCEMENT` | `false` | Enables automated age-based YouTube compliance cleanup when `true`. |
| `IDEA_GATE_WORKSPACES` | `""` | Comma-separated workspace UUIDs or `*` to enable Kanban column gate. |
| `IDEA_GATE_COLUMN` | `""` | Target Kanban column name guarded by the gate. |
| `IDEA_GATE_TEMPLATE_PATH` | `""` | Optional template file whose lines act as unresolved placeholders. |
| `IDEA_GATE_REQUIRED_SECTIONS` / `NO_BLANK_SECTIONS` | `""` | Comma-separated required / placeholder-checked section headings. |
| `IDEA_GATE_SECTION_ALIASES` / `REQUIRED_FIELDS` | `{}` | JSON maps for heading aliases and `Key: value` required metadata patterns. |
| `IDEA_GATE_BLANK_PATTERN` | `\[\s*\??[^\]]{0,12}\]` | Regex matching unresolved placeholder brackets. |

## MCP OAuth, Monitoring & Optional Intelligence

| Variable | Default | Description |
|---|---|---|
| `MCP_PUBLIC_BASE_URL` / `MCP_OAUTH_ISSUER_URL` | `APP_URL` | Public HTTPS origins advertised in OAuth 2.1 `.well-known` discovery metadata. |
| `REDIS_URL` | `""` | Optional Redis cache backend for multi-worker setups. |
| `SENTRY_DSN` | `""` | Optional Sentry error reporting DSN. |
| `SENTRY_TRACES_SAMPLE_RATE` / `PROFILES_SAMPLE_RATE` | `0.1` / `0.0` | Keep profiling off on 512 MB instances. |
| `INTELLIGENCE_INTERNAL_URL`, `INTELLIGENCE_PUBLIC_URL`, `STUDIO_DEPLOYMENT_ID`, `STUDIO_SHARED_SECRET`, `STUDIO_BASE_URL` | `""` | Optional hosted Intelligence integration. Leaving **any** blank keeps PunchyPea in pure OSS mode with zero billing UI (`INTELLIGENCE_ENABLED=false`). |
