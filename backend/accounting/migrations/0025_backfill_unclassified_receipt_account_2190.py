from django.db import migrations


def backfill(apps, schema_editor):
    """M-015: يضمن وجود 2190 «قبض غير مصنّف — التزام» في كل شركة قائمة."""
    Company = apps.get_model("core", "Company")
    ChartOfAccount = apps.get_model("accounting", "ChartOfAccount")
    for company in Company.objects.all().iterator():
        ChartOfAccount.objects.get_or_create(
            company=company,
            code="2190",
            defaults={"name": "قبض غير مصنّف — التزام", "kind": "liability", "is_active": True},
        )


class Migration(migrations.Migration):
    dependencies = [("accounting", "0021_chartofaccount_control_role"), ("core", "0001_initial")]
    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
