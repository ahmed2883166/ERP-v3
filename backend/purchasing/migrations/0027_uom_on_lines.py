"""وحدة القياس ومعاملها على بنود فاتورة الشراء ومرتجع المورّد.

الكمية على السطر تبقى بوحدة الإدخال (٣ كراتين × ١٠٠ جنيه)، و`unit_factor`
لقطة المعامل وقت الإدخال؛ كمية المخزون والطبقات تُحسب بالوحدة الأساسية
(الكمية × المعامل). معامل ١ (الافتراضي) يعني صفر تغيير في أي بند قائم.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        # 0025 لا 0026: هجرة حدود خصم المنبع في الطابور تأخذ 0026، وهذا
        # الترحيل لا يعتمد عليها (أعمدة مستقلة) فيبقى الاثنان صالحين
        # أياً كان ترتيب تطبيقهما — ولو نزلت 0026 تبقى أختًا لا سلفًا.
        ("purchasing", "0025_purchaseinvoice_warehouse"),
        ("retail", "0069_units_of_measure"),
    ]

    operations = [
        migrations.AddField(
            model_name="purchaseinvoiceline",
            name="unit",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="retail.unitofmeasure",
                verbose_name="الوحدة",
            ),
        ),
        migrations.AddField(
            model_name="purchaseinvoiceline",
            name="unit_factor",
            field=models.DecimalField(
                blank=True,
                decimal_places=6,
                default=None,
                max_digits=18,
                null=True,
                verbose_name="معامل الوحدة إلى الوحدة الأساسية",
            ),
        ),
        migrations.AddField(
            model_name="purchasereturnline",
            name="unit",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="retail.unitofmeasure",
                verbose_name="الوحدة",
            ),
        ),
        migrations.AddField(
            model_name="purchasereturnline",
            name="unit_factor",
            field=models.DecimalField(
                blank=True,
                decimal_places=6,
                default=None,
                max_digits=18,
                null=True,
                verbose_name="معامل الوحدة إلى الوحدة الأساسية",
            ),
        ),
    ]
