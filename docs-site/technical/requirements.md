# System Requirements

PunchyPea is designed to run on modest single-node VPS hosts or entry-tier PaaS containers, without requiring a separate Redis broker for background job scheduling.

## Runtime & Software Dependencies

| Dependency | Version / Spec | Notes |
|---|---|---|
| **Python** | `3.12+` (`.python-version`) | Production container builds from `python:3.12-slim`. |
| **Django** | `5.1+` (`Django>=5.1,<5.2`) | Paired with `gunicorn>=22.0,<23.0`, `django-ninja`, `django-oauth-toolkit`, `django-allauth`, `whitenoise`, and `django-csp`. |
| **Database** | **PostgreSQL 16+** (`postgres:16-alpine`) | Required for production concurrency (`psycopg[binary]`). SQLite (`sqlite:///db.sqlite3`) is supported for local development only. |
| **FFmpeg** | System `ffmpeg` binary | Required for video metadata inspection, composer frame-strip generation, and `manage.py make_previews` 720p review proxy transcoding. |
| **Node.js** | `20+` | Used at Docker image build time (and local dev) to compile Tailwind CSS v4 (`theme/static_src`). |
| **Pillow** | `Pillow>=10.4,<11.0` | Powers Media Library thumbnails (`400×400`), image resizing, and JPEG `Image.draft()` downscaling. |
| **Redis** | **Optional** | Not required for background jobs (`run_studio_worker` uses PostgreSQL via `django-background-tasks`). Supply `REDIS_URL` only if you want shared multi-worker rate-limit/filmstrip caching across multiple web containers. |

## Hardware, Memory & Connection Budgeting

### RAM & Gunicorn Worker Sizing
- **Baseline footprint:** Importing Django + dependencies costs ~`100 MB` RSS; a warmed Gunicorn worker settles near `~200 MB`.
- **Single-dyno / `512 MB` instances:** The `Dockerfile` default command runs `--workers 1 --threads 4`, leaving headroom for `30 MP` image decoding (~150 MB peak) and video uploads without swapping.
- **Scaling workers:** Budget ~`250 MB` RAM per additional Gunicorn worker before increasing `--workers` (e.g., `docker-compose.prod.yml` uses `--workers 4 --threads 2` assuming `1 GB to 2 GB+` VPS RAM).
- **Avoid `--max-requests`:** Because uploads can reach `1 GB`, Gunicorn `gthread` marks the worker inactive at request start and kills active uploads once the 30s timeout passes. PunchyPea instead bounds memory at the source (`AWS_S3_MAX_MEMORY_SIZE` disk spooling + `Image.draft()`).
- **`MALLOC_ARENA_MAX=2`:** Set in `.profile` for Heroku; on Docker/Render/Railway hosts with high core counts, set `MALLOC_ARENA_MAX=2` in container env vars if running on tight 512 MB memory so glibc thread arenas do not grow unbounded.

### PostgreSQL Connection Budget
- `run_studio_worker` runs **one process with two execution threads** (Thread 1: publishing + confirmation; Thread 2: inbox polling, analytics, maintenance).
- With default concurrency (`PUBLISHER_MAX_CONCURRENT_POSTS=4`, `PUBLISHER_MAX_CONCURRENT_PLATFORM_PUBLISHES=6`) and `--workers 1 --threads 4`, peak DB connection demand stays around **17 connections**, fitting inside entry-tier 20-connection PostgreSQL plans.

## Storage Architecture

| Mode | Configuration | Behavior |
|---|---|---|
| **Local Filesystem** | `STORAGE_BACKEND=local`, `MEDIA_ROOT=/app/media` | Best for single-VPS Docker Compose. `docker-compose.prod.yml` mounts `media_data` read-only into Caddy so Caddy serves `/media/*` directly with HTTP `206` byte ranges (`Accept-Ranges: bytes`), offloading large video streams from Gunicorn. |
| **S3 / Cloudflare R2** | `STORAGE_BACKEND=s3` | **Required on ephemeral PaaS hosts** (Heroku, Railway, Render). Hands out 1-hour presigned URLs (`AWS_QUERYSTRING_EXPIRE=3600`), forces `SERVE_MEDIA=false`, and spools reads to disk above `2 MB` (`AWS_S3_MAX_MEMORY_SIZE=2097152`). Set `CADDY_MEDIA_ROOT=/var/empty` if migrating an existing Compose host to S3. |

## Network, TLS & Security Requirements

- **Public HTTPS Domain:** Required for OAuth 2.0 platform callbacks (`{APP_URL}/social-accounts/callback/{platform}/`), Meta webhooks (`/webhooks/facebook/`, `/webhooks/instagram_login/`), MCP OAuth 2.1 redirect chains (`ALLOWED_REDIRECT_URI_SCHEMES=['https']`), and server-side image/video fetches by Meta/Pinterest/Google Business.
- **Encryption at Rest:** Platform OAuth tokens and per-org credentials are encrypted via `EncryptedTextField` derived from `SECRET_KEY` and `ENCRYPTION_KEY_SALT`. Do not rotate either value without re-encrypting stored credentials.
- **Proxy Awareness:** Set `BB_TRUSTED_PROXIES` (comma-separated proxy IPs) when running behind Cloudflare, nginx, or an ALB so API rate-limiting and audit logs resolve real client IPs from `X-Forwarded-For`.
- **Content Security Policy & HSTS:** `config/settings/production.py` enforces `SECURE_SSL_REDIRECT=True`, 1-year `SECURE_HSTS_SECONDS`, `HttpOnly` sessions, `django-csp` nonces, and `script-src 'none'` on served media.
