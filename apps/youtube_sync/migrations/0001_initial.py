import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("composer", "0023_platformpost_youtube_video_checked_at"),
    ]

    operations = [
        migrations.CreateModel(
            name="YouTubeSchedule",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("privacy", models.CharField(blank=True, default="", max_length=20)),
                ("publish_at", models.DateTimeField(blank=True, null=True)),
                ("live_at", models.DateTimeField(blank=True, null=True)),
                ("synced_at", models.DateTimeField(auto_now=True)),
                (
                    "platform_post",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="yt_schedule",
                        to="composer.platformpost",
                    ),
                ),
            ],
        ),
    ]
