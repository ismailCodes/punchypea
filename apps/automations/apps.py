from django.apps import AppConfig


class AutomationsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.automations"
    verbose_name = "Automations"

    def ready(self):
        from django.db.models.signals import post_migrate

        post_migrate.connect(self._register_tasks, sender=self)

    @staticmethod
    def _register_tasks(sender, **kwargs):
        from apps.automations.tasks import (
            DISCOVERY_INTERVAL_SECONDS,
            IDEA_REFS_POLL_INTERVAL_SECONDS,
            TRENDING_AUDIO_INTERVAL_SECONDS,
            WEEKLY_DIGEST_INTERVAL_SECONDS,
            poll_settled_idea_references,
            run_weekly_analytics_digest,
            run_weekly_idea_discovery,
            run_weekly_trending_audio,
        )
        from apps.common.background import register_recurring_task

        register_recurring_task(
            poll_settled_idea_references,
            repeat=IDEA_REFS_POLL_INTERVAL_SECONDS,
            verbose_name="poll_settled_idea_references",
        )
        register_recurring_task(
            run_weekly_idea_discovery,
            repeat=DISCOVERY_INTERVAL_SECONDS,
            verbose_name="run_weekly_idea_discovery",
        )
        register_recurring_task(
            run_weekly_analytics_digest,
            repeat=WEEKLY_DIGEST_INTERVAL_SECONDS,
            verbose_name="run_weekly_analytics_digest",
        )
        register_recurring_task(
            run_weekly_trending_audio,
            repeat=TRENDING_AUDIO_INTERVAL_SECONDS,
            verbose_name="run_weekly_trending_audio",
        )
