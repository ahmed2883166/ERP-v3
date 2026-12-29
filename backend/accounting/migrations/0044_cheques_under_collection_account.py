# شيكات برسم التحصيل — ربط الحساب (العُرف المحاسبي عند إيداع الشيك).

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0043_accountingsettings_expired_package_revenue_account"),
    ]

    operations = [
        migrations.AddField(
            model_name="accountingsettings",
            name="cheques_under_collection_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="settings_cheques_under_collection",
                to="accounting.chartofaccount",
                verbose_name="شيكات برسم التحصيل",
            ),
        ),
    ]
