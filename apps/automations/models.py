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
