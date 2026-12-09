from django.contrib import admin

from .models import AutomationRun


@admin.register(AutomationRun)
class AutomationRunAdmin(admin.ModelAdmin):
    list_display = ("workflow_key", "workspace", "target_id", "status", "triggered_by", "created_at", "finished_at")
    list_filter = ("workflow_key", "status", "triggered_by")
    search_fields = ("workspace__name", "target_id")
    readonly_fields = ("id", "created_at", "started_at", "finished_at")
