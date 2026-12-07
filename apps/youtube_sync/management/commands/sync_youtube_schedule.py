"""Mirror YouTube's privacy status and ``publishAt`` onto uploaded YouTube posts.

Intended to run periodically via cron/systemd/launchd. Reads YouTube video
statuses only; never mutates remote videos or ``PlatformPost`` records.
"""

from collections import defaultdict
from datetime import datetime

import httpx
from django.core.management.base import BaseCommand

from apps.composer.models import PlatformPost
from apps.publisher.engine import _provider_and_access_token
from apps.youtube_sync.models import YouTubeSchedule

API = "https://www.googleapis.com/youtube/v3/videos"


def _parse(ts: str | None) -> datetime | None:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")) if ts else None


class Command(BaseCommand):
    help = "Mirror YouTube privacy and publishAt onto uploaded YouTube PlatformPosts."

    def handle(self, *args, **opts):
        posts = (
            PlatformPost.objects.filter(social_account__platform="youtube", status="published")
            .exclude(platform_post_id="")
            .select_related("social_account")
        )
        by_account = defaultdict(list)
        for pp in posts:
            by_account[pp.social_account].append(pp)

        for account, pps in by_account.items():
            _, token = _provider_and_access_token(account)
            headers = {"Authorization": f"Bearer {token}"}
            for i in range(0, len(pps), 50):
                chunk = pps[i : i + 50]
                r = httpx.get(
                    API,
                    params={"part": "status", "id": ",".join(pp.platform_post_id for pp in chunk)},
                    headers=headers,
                    timeout=30,
                )
                r.raise_for_status()
                found = {v["id"]: v.get("status") for v in r.json().get("items", [])}
                for pp in chunk:
                    self._apply(pp, found.get(pp.platform_post_id))

    def _apply(self, pp: PlatformPost, status: dict | None) -> None:
        row, _ = YouTubeSchedule.objects.get_or_create(platform_post=pp)
        before = (row.privacy, row.publish_at, row.live_at)
        if status is None:  # deleted on YouTube
            row.privacy, row.publish_at = "missing", None
        else:
            publish_at = _parse(status.get("publishAt"))
            privacy = status.get("privacyStatus", "")
            if privacy == "public" and publish_at is None and row.publish_at:
                row.live_at = row.publish_at
            row.privacy, row.publish_at = privacy, publish_at
        row.save()
        if (row.privacy, row.publish_at, row.live_at) != before:
            self.stdout.write(f"{pp.platform_post_id} {row.privacy} {row.publish_at or row.live_at or '-'}")
