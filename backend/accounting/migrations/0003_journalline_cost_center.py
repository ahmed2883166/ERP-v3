# Generated for ERP-v3 — optional cost-center FK on journal lines.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0002_initial"),
        ("cost_centers", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="journalline",
            name="cost_center",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="journal_lines",
                to="cost_centers.costcenter",
                verbose_name="مركز التكلفة",
            ),
        ),
    ]
