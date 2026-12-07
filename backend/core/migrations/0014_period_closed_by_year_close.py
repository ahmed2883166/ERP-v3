from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0013_supplier_advance_counter"),
    ]

    operations = [
        migrations.AddField(
            model_name="period",
            name="closed_by_year_close",
            field=models.BooleanField(default=False, verbose_name="أُغلقت بإقفال السنة"),
        ),
    ]
