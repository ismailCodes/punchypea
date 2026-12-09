# Platform OAuth & API Setup

PunchyPea connects directly to official first-party social platform APIs. Configure credentials globally in `.env` (which takes precedence) or per organization in Django Admin (`/admin/` → **Credentials → Platform credentials** as a superuser).

## OAuth Callback URI Reference

All OAuth callbacks share the same route pattern (`{APP_URL}` must use `https://` in production):

```text
{APP_URL}/social-accounts/callback/{platform}/
```

| Platform | Callback URI | Webhook URL (if applicable) |
|---|---|---|
| **Facebook** | `{APP_URL}/social-accounts/callback/facebook/` | `{APP_URL}/webhooks/facebook/` |
| **Instagram (FB Login)** | `{APP_URL}/social-accounts/callback/instagram/` | `{APP_URL}/webhooks/facebook/` |
| **Instagram (Direct Login)** | `{APP_URL}/social-accounts/callback/instagram_login/` | `{APP_URL}/webhooks/instagram_login/` |
| **Threads** | `{APP_URL}/social-accounts/callback/threads/` | None |
| **LinkedIn Personal** | `{APP_URL}/social-accounts/callback/linkedin_personal/` | None |
| **LinkedIn Company** | `{APP_URL}/social-accounts/callback/linkedin_company/` | None |
| **TikTok** | `{APP_URL}/social-accounts/callback/social1/` *(note `social1`)* | None |
| **YouTube** | `{APP_URL}/social-accounts/callback/youtube/` | None |
| **Google Business Profile** | `{APP_URL}/social-accounts/callback/google_business/` | None |
| **Pinterest** | `{APP_URL}/social-accounts/callback/pinterest/` | None |
| **Bluesky / Mastodon / DEV.to** | No OAuth developer app needed | None |

---

## Meta (Facebook, Instagram & Threads)

One Meta **Business** app covers Facebook, Instagram (both Facebook Login and Instagram Login), and Threads, with distinct App IDs/Secrets where noted below.

### 1. Facebook & Instagram (via Facebook Login)
1. Create a **Business** app in [Meta for Developers](https://developers.facebook.com/) and copy the plain **App ID** and **App Secret** (`PLATFORM_FACEBOOK_APP_ID`, `PLATFORM_FACEBOOK_APP_SECRET`).
2. Add these Use Cases and optional permissions:
   - **Manage everything on your Page:** `pages_manage_posts`, `pages_manage_engagement`, `pages_read_engagement`, `pages_read_user_content`, `pages_manage_metadata`, `read_insights`
   - **Messenger from Meta:** `pages_messaging`
   - **Manage messaging & content on Instagram:** `instagram_basic`, `instagram_content_publish`, `instagram_manage_comments`, `instagram_manage_insights`, `instagram_manage_messages`, `pages_manage_metadata`
3. Under **Facebook Login → Settings → Valid OAuth Redirect URIs**, add:
   - `{APP_URL}/social-accounts/callback/facebook/`
   - `{APP_URL}/social-accounts/callback/instagram/`
4. **Configure Webhooks (Critical for Inbox):** Under **Webhooks**, set Callback URL `{APP_URL}/webhooks/facebook/` and Verify Token matching `FACEBOOK_WEBHOOK_VERIFY_TOKEN`, then subscribe to:
   - **Page object:** `feed`, `mention`, `messages`
   - **Instagram object:** `comments`, `mentions`, `messages`
5. Optional agency onboarding: set `PLATFORM_FACEBOOK_CONFIG_ID` (include `instagram_manage_messages` and `pages_manage_metadata` inside that Meta Business Login config).

### 2. Instagram (Direct, via Instagram Login)
Works with **Professional** (Business/Creator) accounts without a linked Facebook Page (`PLATFORM_INSTAGRAM_APP_ID`, `PLATFORM_INSTAGRAM_APP_SECRET`).

1. Add the **Instagram API** use case in your Meta app and copy the **Instagram App ID** and **Instagram App Secret** (different from the Facebook pair).
2. Enable permissions: `instagram_business_basic`, `instagram_business_content_publish`, `instagram_business_manage_comments`, `instagram_business_manage_messages`, `instagram_business_manage_insights`.
3. Add redirect URI `{APP_URL}/social-accounts/callback/instagram_login/` (exact trailing slash).
4. Configure webhook callback `{APP_URL}/webhooks/instagram_login/` with `INSTAGRAM_LOGIN_WEBHOOK_VERIFY_TOKEN` and subscribe to `messages`, `comments`, `mentions`.

::: tip Instagram DMs & Human Agent Access
For Facebook-login Instagram DMs, users must also enable **Instagram Settings → Messages and story replies → Message controls → Connected tools → Allow access to messages**. Keep `PLATFORM_FACEBOOK_HUMAN_AGENT_ENABLED=false` and `PLATFORM_INSTAGRAM_HUMAN_AGENT_ENABLED=false` until Meta explicitly approves Human Agent access.
:::

### 3. Threads
Threads has its **own separate App ID & App Secret** even inside the same Meta app:
1. Add the **Access the Threads API** use case (`threads_basic`, `threads_content_publish`, `threads_manage_insights`, `threads_manage_replies`).
2. Inside the Threads use case **Settings**, add `{APP_URL}/social-accounts/callback/threads/` (never put this in Facebook Login).
3. Copy **Threads App ID** and **Threads App Secret** under **App settings → Basic** into `PLATFORM_THREADS_APP_ID` and `PLATFORM_THREADS_APP_SECRET`. (Passing the Facebook App ID to Threads fails with error `4476002`.)

---

## Google (YouTube & Google Business Profile)

YouTube and Google Business Profile share `PLATFORM_GOOGLE_CLIENT_ID` and `PLATFORM_GOOGLE_CLIENT_SECRET`:

1. Create a project in [Google Cloud Console](https://console.cloud.google.com/).
2. Enable APIs:
   - **YouTube Data API v3** and **YouTube Analytics API**
   - **My Business Account Management API**, **My Business Business Information API**, and **Google My Business API**
3. Create an **OAuth 2.0 Client ID** (Web application) with Authorized redirect URIs:
   - `{APP_URL}/social-accounts/callback/youtube/`
   - `{APP_URL}/social-accounts/callback/google_business/`
4. Required scopes:
   - YouTube: `youtube.upload`, `youtube.readonly`, `youtube.force-ssl`, `yt-analytics.readonly`
   - Google Business Profile: `business.manage`

---

## LinkedIn (Personal Path A vs. Company Path B)

LinkedIn separates OIDC+Share from the **Community Management API**. They are mutually exclusive on a single LinkedIn Developer app:

- **Path A: Personal Only (`PLATFORM_LINKEDIN_PERSONAL_CLIENT_ID` / `SECRET`):**
  - Products (auto-approved): **Sign In with LinkedIn using OpenID Connect**, **Share on LinkedIn**
  - Redirect URI: `{APP_URL}/social-accounts/callback/linkedin_personal/`
  - Scopes: `openid`, `profile`, `email`, `w_member_social`
  - Tokens last ~60 days without refresh tokens and do not include personal inbox comments.
- **Path B: Company Pages + Full Personal (`PLATFORM_LINKEDIN_COMPANY_CLIENT_ID` / `SECRET`):**
  - Product: **Community Management API** *(requires LinkedIn review & Company Page verification)*
  - Redirect URIs: `{APP_URL}/social-accounts/callback/linkedin_personal/` and `{APP_URL}/social-accounts/callback/linkedin_company/`
  - Scopes: `r_basicprofile`, `w_member_social`, `r_member_social`, `w_organization_social`, `r_organization_social`, `rw_organization_admin`
  - If `PLATFORM_LINKEDIN_PERSONAL_*` is omitted, PunchyPea automatically reuses Path B credentials for personal connections (enabling 365-day refresh tokens and inbox comments).

---

## TikTok

1. Create an app at [TikTok Developer Portal](https://developers.tiktok.com/) with **Login Kit** and **Content Posting API**.
2. Set redirect URI using the `social1` slug (TikTok rejects `tiktok` in callback paths):
   ```text
   {APP_URL}/social-accounts/callback/social1/
   ```
3. Scopes: `user.info.basic`, `video.publish`, `video.upload`, `video.list`.
4. Copy **Client Key** and **Client Secret** into `PLATFORM_TIKTOK_CLIENT_KEY` and `PLATFORM_TIKTOK_CLIENT_SECRET`.

---

## Pinterest

1. Create an app at [Pinterest Developer Portal](https://developers.pinterest.com/).
2. Add redirect URI `{APP_URL}/social-accounts/callback/pinterest/`.
3. Scopes: `user_accounts:read`, `boards:read`, `boards:write`, `pins:read`, `pins:write`.
4. Set `PLATFORM_PINTEREST_APP_ID` and `PLATFORM_PINTEREST_APP_SECRET`.

---

## Zero-App Channels (Bluesky, Mastodon, DEV.to)

| Platform | How Users Connect |
|---|---|
| **Bluesky** | Handle + **App Password** generated at `bsky.app` → *Settings → Privacy and Security → App Passwords*. |
| **Mastodon** | Instance URL (e.g., `mastodon.social`); PunchyPea dynamically registers an OAuth client per instance (`MastodonAppRegistration`). |
| **DEV.to** | Personal API key from `dev.to/settings/extensions`; posts publish as Markdown articles. |
