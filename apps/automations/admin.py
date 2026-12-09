from django.contrib import admin

from .models import AutomationRun, TrendingAudioTrack


@admin.register(AutomationRun)
class AutomationRunAdmin(admin.ModelAdmin):
    list_display = ("workflow_key", "workspace", "target_id", "status", "triggered_by", "created_at", "finished_at")
    list_filter = ("workflow_key", "status", "triggered_by")
    search_fields = ("workspace__name", "target_id")
    readonly_fields = ("id", "created_at", "started_at", "finished_at")


@admin.register(TrendingAudioTrack)
class TrendingAudioTrackAdmin(admin.ModelAdmin):
    list_display = ("title", "artist", "workspace", "status", "hit_count", "total_likes", "last_seen_at")
    list_filter = ("status",)
    search_fields = ("title", "artist", "workspace__name")
    readonly_fields = ("id", "fingerprint", "first_seen_at", "last_seen_at")
