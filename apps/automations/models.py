"""Models for native background automations and audit logs."""

from __future__ import annotations

import uuid

from django.db import models

from apps.common.managers import WorkspaceScopedManager


class AutomationRun(models.Model):
    """Audit log entry for a manual or scheduled workflow execution."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"

    class TriggeredBy(models.TextChoices):
        MANUAL = "manual", "Manual"
        SCHEDULED = "scheduled", "Scheduled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(
        "workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="automation_runs",
    )
    workflow_key = models.CharField(max_length=80, db_index=True)
    target_id = models.CharField(max_length=120, blank=True, default="", db_index=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.QUEUED,
        db_index=True,
    )
    triggered_by = models.CharField(
        max_length=20,
        choices=TriggeredBy.choices,
        default=TriggeredBy.MANUAL,
    )
    summary_json = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True, default="")
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = WorkspaceScopedManager()

    class Meta:
        db_table = "automations_automation_run"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["workspace", "workflow_key", "-created_at"]),
            models.Index(fields=["workspace", "target_id", "-created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.workflow_key} ({self.status}) [{self.workspace_id}]"


class TrendingAudioTrack(models.Model):
    """Weekly discovered short-form audio track scoped to a workspace."""

    class Status(models.TextChoices):
        TRENDING = "trending", "Trending"
        SAVED = "saved", "Saved"
        CLEARED = "cleared", "Cleared"
        USED = "used", "Used"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(
        "workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="trending_audio_tracks",
    )
    fingerprint = models.CharField(max_length=64)
    title = models.CharField(max_length=255)
    artist = models.CharField(max_length=255)
    platforms_trending = models.JSONField(default=list, blank=True)
    regions = models.JSONField(default=list, blank=True)
    niche_queries = models.JSONField(default=list, blank=True)
    hit_count = models.PositiveIntegerField(default=0)
    total_likes = models.BigIntegerField(default=0)
    usage_context = models.CharField(max_length=255, blank=True, default="")
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.TRENDING,
        db_index=True,
    )
    notes = models.TextField(blank=True, default="")
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)

    objects = WorkspaceScopedManager()

    class Meta:
        db_table = "automations_trending_audio_track"
        ordering = ["-hit_count", "-total_likes", "-last_seen_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "fingerprint"],
                name="unique_trending_audio_fingerprint_per_workspace",
            ),
        ]
        indexes = [
            models.Index(fields=["workspace", "status", "-hit_count"]),
        ]

    def __str__(self) -> str:
        return f"{self.artist} — {self.title} ({self.status})"
