# Generated for ERP-v3 year-end closing (hand-written, verified with makemigrations --check).
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0003_journalline_cost_center"),
        ("core", "0006_company_insurance_claim_counter_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="fiscalyear",
            name="closing_entry",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="closes_fiscal_year",
                to="accounting.journalentry",
                verbose_name="قيد الإقفال",
            ),
        ),
    ]
