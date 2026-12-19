from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0025_merge_20261219_0810"),
    ]

    operations = [
        migrations.AddField(
            model_name="accountingsettings",
            name="landed_cost_pending_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="settings_landed_cost_pending",
                to="accounting.chartofaccount",
                verbose_name="حساب توزيع تكلفة إضافية معلّق",
            ),
        ),
        migrations.AddField(
            model_name="accountingsettings",
            name="landed_cost_rounding_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="settings_landed_cost_rounding",
                to="accounting.chartofaccount",
                verbose_name="حساب فروق تقريب التكلفة الإضافية",
            ),
        ),
        migrations.AddField(
            model_name="accountingsettings",
            name="landed_cost_nonrecoverable_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=models.PROTECT,
                related_name="settings_landed_cost_nonrecoverable",
                to="accounting.chartofaccount",
                verbose_name="حساب تكلفة محمّلة غير قابلة للاسترداد",
            ),
        ),
    ]
