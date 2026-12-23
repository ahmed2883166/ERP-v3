# بند ٤٧: عملة فاتورة الزيارة وسعر صرفها، وسعر صرف التحصيل ومبلغه بالأساسي.
#
# فاتورة الزيارة كانت بلا عملة، فزيارة بعملة أجنبية لا يمكن تسجيلها أصلًا.
# المبالغ على الفاتورة تبقى بعملة الوثيقة (ما يراه المريض والمطالبة)، والقيد
# والذمم تُرحَّل بالأساسي بسعر الصرف. الحقول الجديدة كلها nullable أو افتراضية
# (1) فلا تتغير أي فاتورة قائمة ولا أي تحصيل قائم.
import decimal

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("medical", "0013_insuranceopening_collected")]

    operations = [
        migrations.AddField(
            model_name="visitinvoice",
            name="currency",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="visit_invoices",
                to="core.currency",
                verbose_name="العملة",
            ),
        ),
        migrations.AddField(
            model_name="visitinvoice",
            name="exchange_rate",
            field=models.DecimalField(
                decimal_places=6, default=decimal.Decimal("1"), max_digits=14, verbose_name="سعر الصرف"
            ),
        ),
        migrations.AddField(
            model_name="visitpayment",
            name="exchange_rate",
            field=models.DecimalField(
                blank=True, decimal_places=6, max_digits=14, null=True, verbose_name="سعر صرف التحصيل"
            ),
        ),
        migrations.AddField(
            model_name="visitpayment",
            name="base_amount",
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=15, null=True, verbose_name="المبلغ بالأساسي"
            ),
        ),
    ]
