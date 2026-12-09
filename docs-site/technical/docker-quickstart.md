# Docker Compose Quickstart

Run PunchyPea on any Linux VPS or local machine in under five minutes using Docker Compose.

## Production Deployment (Recommended 5-Container Stack)

`docker-compose.yml` paired with `docker-compose.prod.yml` launches five services cleanly:
1. **`postgres`** — `postgres:16-alpine` with persistent `postgres_data` volume and `pg_isready` health check.
2. **`migrate`** — One-shot initialization container running `python manage.py migrate --noinput` (also registers recurring background tasks via `post_migrate` hooks).
3. **`app`** — Gunicorn (`config.wsgi:application --bind 0.0.0.0:8000 --workers 4 --threads 2`) with `DJANGO_SETTINGS_MODULE=config.settings.production`.
4. **`worker`** — `python manage.py run_studio_worker` two-thread DB-backed background dispatcher (no Redis required; handles publishing, confirmations, inbox sync, analytics, cleanups).
5. **`caddy`** — `caddy:2-alpine` reverse proxy providing automatic Let's Encrypt HTTPS (`80`/`443`) and read-only `/media/*` static byte-range serving from the shared `media_data` volume.

### 1. Clone and Prepare `.env`

```bash
git clone https://github.com/ismailCodes/punchypea.git
cd punchypea
cp .env.example .env
```

Generate strong secrets (for example with Python):

```bash
python3 -c "import secrets; print('SECRET_KEY=' + secrets.token_urlsafe(50)); print('ENCRYPTION_KEY_SALT=' + secrets.token_urlsafe(32))"
```

Update `.env` with your production domain, database password, and sign-up policy:

```dotenv
SECRET_KEY=<generated-50-plus-char-secret>
ENCRYPTION_KEY_SALT=<generated-32-plus-char-salt>
DEBUG=false
ALLOWED_HOSTS=studio.yourdomain.com
APP_URL=https://studio.yourdomain.com
APP_DOMAIN=studio.yourdomain.com
DATABASE_URL=postgres://postgres:<strong-password>@postgres:5432/brightbean
SIGNUP_MODE=invite
```

::: warning Lock Down `SIGNUP_MODE` on Public Servers
Because your studio must be reachable over public HTTPS for OAuth callbacks and webhooks, leaving `SIGNUP_MODE=open` allows anyone on the internet to create an account. For private teams or agencies, set `SIGNUP_MODE=invite` (or `closed`) and invite teammates from **Settings → Team Members**.
:::

### 2. Configure `Caddyfile` & Launch

Inspect `Caddyfile` (it reads `{$APP_DOMAIN:localhost}` and `{$CADDY_MEDIA_ROOT:/app/media}` from `.env`):

```txt
{$APP_DOMAIN:localhost} {
    handle_path /media/* {
        header {
            X-Content-Type-Options nosniff
            Strict-Transport-Security "max-age=31536000; includeSubDomains; preload"
        }
        root * {$CADDY_MEDIA_ROOT:/app/media}
        file_server
    }

    handle {
        reverse_proxy app:8000
    }

    encode gzip
}
```

Ensure DNS `A`/`AAAA` records for `studio.yourdomain.com` point to your server, then build and start the stack:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Create your initial superuser account:

```bash
docker compose exec app python manage.py createsuperuser
```

Visit `https://studio.yourdomain.com`, sign in, and visit `/admin/` if you want to configure per-organization platform credentials instead of `.env`.

### 3. Updating Your Instance

```bash
git pull
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Because the `migrate` service completes before `app` and `worker` start, database migrations and recurring task registrations apply automatically on every upgrade.

---

## Local Docker Development Stack

For local testing without TLS/Caddy, run the base `docker-compose.yml` + automatic `docker-compose.override.yml`:

```bash
cp .env.example .env
# In .env, set DATABASE_URL=postgres://postgres:postgres@postgres:5432/brightbean
docker compose up -d --build
docker compose exec app python manage.py createsuperuser
```

This runs Django `runserver` at `http://localhost:8000`, `run_studio_worker`, PostgreSQL 16, and a live `tailwind` container (`npm run start`) watching CSS updates.

---

## PaaS Deployments (Railway, Render, Heroku)

PunchyPea ships first-party deployment manifests for managed PaaS hosts:

| Platform | Manifest | Key Requirements |
|---|---|---|
| **Railway** | `railway.toml` | Dockerfile build with `web` (runs `migrate` on start), `worker` (`python manage.py run_studio_worker`), and managed PostgreSQL. Configure `STORAGE_BACKEND=s3`. |
| **Render** | `render.yaml` | Blueprint for Docker web + worker + PostgreSQL (`STORAGE_BACKEND=s3`). Use paid instances (free tiers sleep and miss scheduled posts). |
| **Heroku** | `Procfile` + `app.json` | Uses Basic+ dynos (Eco dynos break worker uptime), runs `worker: python manage.py run_studio_worker --duration 3600` for clean hourly memory recycling, and sources `.profile` (`MALLOC_ARENA_MAX=2`). Set `STORAGE_BACKEND=s3`. |

::: tip Ephemeral Filesystems Require `STORAGE_BACKEND=s3`
Heroku, Railway, and Render wipe local container disks on every deploy or dyno restart. Connect Cloudflare R2 or AWS S3 (`STORAGE_BACKEND=s3`) before uploading media on any PaaS host.
:::
