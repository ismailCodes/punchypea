"""Background tasks for native StudioWorker (general lane) automations."""

from __future__ import annotations

import logging

from background_task import background

logger = logging.getLogger(__name__)

IDEA_REFS_POLL_INTERVAL_SECONDS = 1800  # 30 minutes
DISCOVERY_INTERVAL_SECONDS = 86400  # daily check for due workspaces
WEEKLY_DIGEST_INTERVAL_SECONDS = 86400  # daily check for due workspaces


@background(schedule=0)
def run_idea_reference_lookup_task(run_id: str) -> None:
    """Execute one queued competitor-reference lookup AutomationRun."""
    from apps.automations.services import execute_idea_reference_run

    try:
        execute_idea_reference_run(run_id)
    except Exception:
        logger.exception("run_idea_reference_lookup_task failed for run_id=%s", run_id)


@background(schedule=0)
def poll_settled_idea_references() -> None:
    """Pull competitor references for settled Idea cards when auto_enabled is True."""
    from apps.automations.services import poll_settled_ideas_for_all_workspaces

    try:
        poll_settled_ideas_for_all_workspaces()
    except Exception:
        logger.exception("poll_settled_idea_references failed")


@background(schedule=0)
def run_weekly_idea_discovery() -> None:
    """Run weekly idea discovery for due workspaces."""
    from apps.automations.services import run_due_weekly_discoveries

    try:
        run_due_weekly_discoveries()
    except Exception:
        logger.exception("run_weekly_idea_discovery failed")


@background(schedule=0)
def run_weekly_analytics_digest() -> None:
    """Run weekly analytics digest generation for due workspaces."""
    from apps.automations.services import run_due_weekly_digests

    try:
        run_due_weekly_digests()
    except Exception:
        logger.exception("run_weekly_analytics_digest failed")
