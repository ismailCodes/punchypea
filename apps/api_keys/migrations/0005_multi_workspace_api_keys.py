import django.db.models.deletion
from django.db import migrations, models


def _backfill_api_key_organization(apps, schema_editor):
    ApiKey = apps.get_model("api_keys", "ApiKey")
    for key in ApiKey.objects.select_related("workspace").filter(organization__isnull=True):
        if key.workspace_id is not None:
            key.organization_id = key.workspace.organization_id
            key.save(update_fields=["organization_id"])


class Migration(migrations.Migration):
    dependencies = [
        ("api_keys", "0004_usage_hourly_and_cap_overrides"),
        ("organizations", "0002_organization_billing_email"),
        ("social_accounts", "0001_initial"),
        ("workspaces", "0003_alter_workspace_primary_color_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="apikey",
            name="organization",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="api_keys",
                to="organizations.organization",
            ),
        ),
        migrations.RunPython(_backfill_api_key_organization, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="apikey",
            name="organization",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="api_keys",
                to="organizations.organization",
            ),
        ),
        migrations.AlterField(
            model_name="apikey",
            name="workspace",
            field=models.ForeignKey(
                blank=True,
                help_text="Bound workspace for single_workspace keys (optional default otherwise).",
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="api_keys",
                to="workspaces.workspace",
            ),
        ),
        migrations.AddField(
            model_name="apikey",
            name="scope_mode",
            field=models.CharField(
                choices=[
                    ("single_workspace", "Single workspace"),
                    ("selected_workspaces", "Selected workspaces"),
                    ("all_workspaces", "All accessible workspaces"),
                ],
                db_index=True,
                default="single_workspace",
                max_length=24,
            ),
        ),
        migrations.AddField(
            model_name="apikey",
            name="account_scope",
            field=models.CharField(
                choices=[
                    ("allowlist", "Selected social accounts"),
                    ("workspace_only", "Workspace data only (no social accounts)"),
                ],
                default="allowlist",
                max_length=24,
            ),
        ),
        migrations.AddField(
            model_name="apikey",
            name="workspaces",
            field=models.ManyToManyField(
                blank=True,
                help_text="Explicit workspace allowlist when scope_mode='selected_workspaces'.",
                related_name="scoped_api_keys",
                to="workspaces.workspace",
            ),
        ),
        migrations.AlterField(
            model_name="apikey",
            name="social_accounts",
            field=models.ManyToManyField(
                blank=True,
                help_text="Explicit allowlist of accounts this key may act on (required when account_scope='allowlist').",
                related_name="api_keys",
                to="social_accounts.socialaccount",
            ),
        ),
        migrations.AddIndex(
            model_name="apikey",
            index=models.Index(fields=["organization", "revoked_at"], name="idx_apikey_org_revoked"),
        ),
    ]
