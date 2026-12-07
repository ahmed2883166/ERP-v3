from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0007_journal_entry_branch"),
        ("core", "0011_company_subcontractor_certificate_counter"),
    ]

    operations = [
        migrations.AddField(
            model_name="journalline",
            name="branch",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="journal_lines",
                to="core.branch",
                verbose_name="فرع السطر",
            ),
        ),
    ]
