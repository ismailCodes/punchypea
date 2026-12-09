"""Make 720p, ~2 Mbps preview copies of library videos for fast playback.

High-bitrate originals (e.g. 4K at 45 Mbps) can stall remote previews and reviews.
Copies are written alongside uploads at ``MediaAsset.preview_name`` and are never
published. Each run also prunes orphaned copies whose ``MediaAsset`` no longer
exists (or is not a video).

Usage:
    python manage.py make_previews                 # all active library videos
    python manage.py make_previews --pending-only  # only videos on posts awaiting review
    python manage.py make_previews --asset <uuid>  # specific assets
"""

import os

from django.core.management.base import BaseCommand

from apps.media_library.models import MediaAsset
from apps.media_library.services import generate_video_preview


class Command(BaseCommand):
    help = "Make 720p compressed preview copies for video assets."

    def add_arguments(self, parser):
        parser.add_argument("--asset", action="append", default=[], help="MediaAsset id (repeatable).")
        parser.add_argument(
            "--pending-only",
            action="store_true",
            help="Only transcode videos attached to posts awaiting review.",
        )
        parser.add_argument("--force", action="store_true", help="Remake copies that already exist.")

    def handle(self, *args, **options):
        all_videos = MediaAsset.objects.filter(media_type=MediaAsset.MediaType.VIDEO)
        self.prune(all_videos)

        assets = all_videos
        if options["asset"]:
            assets = assets.filter(id__in=options["asset"])
        elif options["pending_only"]:
            assets = assets.filter(post_usages__post__platform_posts__status="pending_review").distinct()

        for asset in assets:
            if not asset.file:
                continue
            storage = asset.file.storage
            if storage.exists(asset.preview_name) and not options["force"]:
                self.stdout.write(f"{asset.id}: preview exists")
                continue
            if generate_video_preview(asset, force=options["force"]):
                size_mb = asset.preview_size // 1024 // 1024
                self.stdout.write(f"{asset.id}: preview {size_mb} MB")
            else:
                self.stderr.write(f"{asset.id}: preview generation failed or skipped")

    def prune(self, videos):
        """Remove orphaned preview files whose video ``MediaAsset`` was deleted."""
        active_ids = {str(i) for i in videos.values_list("id", flat=True)}
        location = getattr(MediaAsset().file.storage, "location", None)
        if not location:
            return
        folder = os.path.join(location, "media_library", "previews")
        if not os.path.isdir(folder):
            return
        for name in os.listdir(folder):
            if name.split(".")[0] not in active_ids:
                os.remove(os.path.join(folder, name))
                self.stdout.write(f"{name}: removed orphaned preview")
