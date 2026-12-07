from django.apps import AppConfig


class YouTubeSyncConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.youtube_sync"
    verbose_name = "YouTube schedule sync"
