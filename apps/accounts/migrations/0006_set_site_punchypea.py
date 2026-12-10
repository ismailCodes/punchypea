from urllib.parse import urlparse

from django.conf import settings
from django.db import migrations


def set_site(apps, schema_editor):
    Site = apps.get_model("sites", "Site")
    app_url = getattr(settings, "APP_URL", "http://localhost:8000")
    parsed = urlparse(app_url)
    domain = parsed.netloc or parsed.path or "localhost:8000"
    name = getattr(settings, "BRAND_NAME", "PunchyPea") or "PunchyPea"
    Site.objects.update_or_create(
        id=1,
        defaults={"domain": domain, "name": name},
    )


def reset_site(apps, schema_editor):
    Site = apps.get_model("sites", "Site")
    Site.objects.filter(id=1).update(domain="studio.brightbean.xyz", name="Brightbean")


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0005_add_review_banner_dismissed_at"),
        ("sites", "0002_alter_domain_unique"),
    ]
    operations = [migrations.RunPython(set_site, reset_site)]
