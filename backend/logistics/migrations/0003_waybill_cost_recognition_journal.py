import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0006_period_balances"),
        ("logistics", "0002_driver_branch_driver_owner_driver_vehicle_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="waybill",
            name="cost_recognition_journal",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="waybill_cost_recognitions",
                to="accounting.journalentry",
                verbose_name="قيد إثبات تكلفة النقل عند الفوترة",
            ),
        ),
    ]
