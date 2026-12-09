# Multi-Platform Composer & Media Library

Write once, adapt per network, attach images or up to 1 GB videos, and queue across **11 social platforms (13 first-party connectors)** from one composer.

## Supported Channels (11 Platforms / 13 Connectors)

PunchyPea integrates straight into official first-party platform APIs (`providers/`) with no third-party aggregator sitting in between:

| Connector Slug | Platform | Publishing | Comments | DMs | Insights |
|---|---|:---:|:---:|:---:|:---:|
| `facebook` | Facebook Pages | ✓ | ✓ | ✓ | ✓ |
| `instagram` | Instagram (via Facebook Login) | ✓ | ✓ | ✓ | ✓ |
| `instagram_login` | Instagram Direct (via Instagram Login) | ✓ | ✓ | ✓ | ✓ |
| `linkedin_personal` | LinkedIn Personal | ✓ | ✓ *(Path B)* | - | ✓ |
| `linkedin_company` | LinkedIn Company Pages | ✓ | ✓ | - | ✓ |
| `tiktok` | TikTok | ✓ | - | - | ✓ |
| `youtube` | YouTube (Videos & Shorts) | ✓ | ✓ | - | ✓ *(Native reports)* |
| `pinterest` | Pinterest (with Board picker) | ✓ | - | - | ✓ |
| `threads` | Threads | ✓ | ✓ | - | ✓ |
| `bluesky` | Bluesky | ✓ | ✓ | - | - |
| `google_business` | Google Business Profile | ✓ | - | - | ✓ |
| `mastodon` | Mastodon | ✓ | ✓ | - | - |
| `devto` | DEV.to (Markdown articles) | ✓ | - | - | - |

## Post Composer (`/workspace/<id>/compose/`)

Click **+ New** (or **Promote to Post** from a Visual Canvas / Idea card) to open the split-pane Composer with live channel previews on the right.

![PunchyPea Multi-Platform Composer showing Bluesky and Instagram overrides, live preview cards, first comment, and category selector](/images/desktop/composer.png)

### Key Composer Capabilities
- **Per-Platform Overrides:** Start with a shared caption and media set, then click **+ Customize `<platform>`** to tailor captions, titles, Pinterest boards, TikTok privacy settings, YouTube categories (`YOUTUBE_DEFAULT_CATEGORY_ID`, default `22`), or media per channel.
- **Wire-Accurate Character Counting (`caption_wire_length`):** Certain APIs escape reserved punctuation on the wire (e.g., LinkedIn escapes reserved characters so each costs two wire characters). PunchyPea counts wire-escaped characters directly inside the Composer counter and exposes `char_limit` and `escaped_chars` via `/api/v1/accounts` and MCP `list_accounts`.
- **First Comment Scheduling:** Schedule an automated follow-up comment (`PUBLISHER_FIRST_COMMENT_DELAY`, default `120` seconds after the main post goes live, with `PUBLISHER_FIRST_COMMENT_MAX_RETRIES=3`).
- **Format Classification (`L` / `S` / `P`):** Throughout the Composer, Calendar, and Approval Queue, PunchyPea tags every post automatically from its attached media:
  - **`L` (Long video):** Horizontal video or video longer than `180` seconds.
  - **`S` (Short):** Vertical or square video (`height >= width`) with duration `<= 180` seconds.
  - **`P` (Post):** Text, image, or carousel post with no video.
- **Templates, Categories, Version History & CSV Import:** Save repeatable post layouts as templates, organize campaigns by Content Category and internal team tags, inspect `PostVersion` snapshots (including word-level diffs in Approvals), or batch-import posts via CSV (`5 MB` max upload in `views.py`).

## Media Library & Folders

Open **Workspace Settings → Media Library** (or **Organization Settings → Media Library** for shared org assets) to organize images, videos, GIFs, and documents across nested folders and starred favorites.

![PunchyPea Media Library showing folders, filter pills, video/image thumbnails, and asset dimensions](/images/desktop/media-library.png)

### Upload Limits, Transcoding & Byte-Range Video Streaming

| Spec / Feature | Behavior & Default Configuration |
|---|---|
| **Image limits** | `20 MB` max file size (`MEDIA_LIBRARY_MAX_IMAGE_SIZE`), `30,000,000` pixel cap (`MEDIA_LIBRARY_MAX_IMAGE_PIXELS`) enforced after JPEG `Image.draft()` downscaling to protect 512 MB workers. |
| **Video limit** | `1 GB` (`1,073,741,824` bytes) default upload ceiling (`MEDIA_LIBRARY_MAX_VIDEO_SIZE`), configurable per deployment. |
| **Thumbnail & 720p Preview Proxy** | `400×400` thumbnails and **720p (~2 Mbps) H.264 / 96k AAC `+faststart` MP4 proxies** (`crf=26`, `maxrate=2M`, `bufsize=4M`) are generated automatically on upload via `StudioWorker` (`process_media_asset`), or backfilled anytime with `python manage.py make_previews` (which only prunes orphaned proxies after their `MediaAsset` is deleted). All video preview surfaces (Media Library, Composer, Approvals, and Ideas) **default to 720p** and provide an inline **`720p` / `Original`** quality toggle that preserves playback position and persists your preference. |
| **HTTP `206` Byte-Range Video Streaming** | Django's `serve_ranged` (`config/urls.py`) serves `/media/` uploads with `Accept-Ranges: bytes`, caps open-ended `bytes=N-` requests at **`16 MB`** (`RANGE_CHUNK`) so Safari/Chrome scrub smoothly without holding worker threads, and sets `Content-Security-Policy: script-src 'none'`. In production Docker Compose, Caddy serves `/media/` directly from the `media_data` volume. |
| **Unsplash & Storage Backends** | Optional `UNSPLASH_ACCESS_KEY` enables stock photo search and one-click import. Supports local disk (`STORAGE_BACKEND=local`) or S3 / Cloudflare R2 (`STORAGE_BACKEND=s3`) with `AWS_S3_MAX_MEMORY_SIZE=2097152` (2 MB) disk spooling so large videos never exhaust RAM. |
| **Org Storage Quotas** | Optional `STORAGE_QUOTA_ENABLED=true` guards against unbounded bucket growth (`5 GB` default fallback, overrideable via `OrgSetting`). |

::: warning Local Storage & Server-Side Platform Fetches
Platforms like Instagram, Facebook, Threads, Pinterest, Google Business Profile, and DEV.to fetch media URLs server-side during publishing. When running `STORAGE_BACKEND=local`, ensure `SERVE_MEDIA=true` (or Caddy's `/media/*` block) serves `PUBLIC_MEDIA_PREFIXES` (`media_library/`, `avatars/`, `workspaces/icons/`) over public HTTPS. Comment attachments always remain behind permission-checked Django views.
:::
