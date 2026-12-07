from django.db import models


class YouTubeSchedule(models.Model):
    """Mirrored YouTube visibility and scheduled go-live timestamp for an upload.

    When videos are uploaded immediately and scheduled on YouTube (``publishAt``),
    the underlying PlatformPost is already ``published``. This table mirrors
    YouTube's status so the calendar and queue can display the video on its
    scheduled go-live date without polluting ``PlatformPost.platform_extra``.
    """

    platform_post = models.OneToOneField(
        "composer.PlatformPost",
        on_delete=models.CASCADE,
        related_name="yt_schedule",
    )
    privacy = models.CharField(max_length=20, blank=True, default="")
    # YouTube's publishAt while the video is private and scheduled.
    publish_at = models.DateTimeField(blank=True, null=True)
    # The publishAt last seen before the video went public (YouTube clears it).
    live_at = models.DateTimeField(blank=True, null=True)
    synced_at = models.DateTimeField(auto_now=True)

    @property
    def is_scheduled(self):
        return self.privacy == "private" and self.publish_at is not None
