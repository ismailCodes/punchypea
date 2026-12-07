"""Make 720p, ~2 Mbps review copies of videos for the approval screen's Preview popup.

High-bitrate originals (e.g. 4K at 45 Mbps) can stall remote reviewers. Copies
are written alongside local uploads at ``MediaAsset.preview_name`` and are never
published. Each run also prunes copies for videos no longer awaiting review.

Usage:
    python manage.py make_previews                 # videos on posts awaiting review
    python manage.py make_previews --asset <uuid>  # specific assets
"""

import os
import subprocess

from django.core.management.base import BaseCommand

from apps.media_library.models import MediaAsset


class Command(BaseCommand):
    help = "Make low-bitrate review copies of videos awaiting approval."

    def add_arguments(self, parser):
        parser.add_argument("--asset", action="append", default=[], help="MediaAsset id (repeatable).")
        parser.add_argument("--force", action="store_true", help="Remake copies that already exist.")

    def handle(self, *args, **options):
        assets = MediaAsset.objects.filter(media_type=MediaAsset.MediaType.VIDEO)
        self.prune(assets)
        if options["asset"]:
            assets = assets.filter(id__in=options["asset"])
        else:
            assets = assets.filter(post_usages__post__platform_posts__status="pending_review").distinct()
        for asset in assets:
            storage = asset.file.storage
            if storage.exists(asset.preview_name) and not options["force"]:
                self.stdout.write(f"{asset.id}: preview exists")
                continue
            try:
                src = asset.file.path
                out = storage.path(asset.preview_name)
            except NotImplementedError:
                self.stderr.write(f"{asset.id}: skipped (storage backend does not expose local paths)")
                continue
            os.makedirs(os.path.dirname(out), exist_ok=True)
            tmp = out + ".part.mp4"
            cmd = [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-i",
                src,
                "-vf",
                "scale=-2:'min(720,ih)'",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "26",
                "-maxrate",
                "2M",
                "-bufsize",
                "4M",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "96k",
                "-movflags",
                "+faststart",
                tmp,
            ]
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode:
                if os.path.exists(tmp):
                    os.remove(tmp)
                self.stderr.write(f"{asset.id}: ffmpeg failed: {r.stderr[-500:]}")
                continue
            os.replace(tmp, out)
            self.stdout.write(f"{asset.id}: preview {os.path.getsize(out) // 1024 // 1024} MB")

    def prune(self, videos):
        pending = {
            str(i)
            for i in videos.filter(post_usages__post__platform_posts__status="pending_review").values_list(
                "id", flat=True
            )
        }
        location = getattr(MediaAsset().file.storage, "location", None)
        if not location:
            return
        folder = os.path.join(location, "media_library", "previews")
        if not os.path.isdir(folder):
            return
        for name in os.listdir(folder):
            if name.split(".")[0] not in pending:
                os.remove(os.path.join(folder, name))
                self.stdout.write(f"{name}: removed, not awaiting review")
