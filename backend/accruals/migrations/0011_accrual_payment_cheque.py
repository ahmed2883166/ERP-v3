"""ربط دفعة الاستحقاق بالشيك الذي سدّدها.

الشيك الصادر المؤجل يوزَّع على استحقاقات مصروف كما يوزَّع على فواتير
الشراء: عند الإصدار تُنشأ ``AccrualPayment`` على البنك المسحوب عليه
(مدين 2120 / دائن البنك)، ومع زوج الحركة الوسيط (مدين البنك / دائن 1155)
يصير الصافي مدين 2120 / دائن 1155. الربط بالشيك هو ما يجعل الارتداد
والإلغاء يعكسان الدفعة.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("cheques", "0021_cheque_allocation_accrual"),
        ("accruals", "0010_accrual_idempotency"),
    ]

    operations = [
        migrations.AddField(
            model_name="accrualpayment",
            name="cheque",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="accrual_payments",
                to="cheques.cheque",
                verbose_name="الشيك",
            ),
        ),
    ]
