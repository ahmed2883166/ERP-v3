# نوع سلع الجدول على الصنف (0 لا يوجد / 1 جدول أول / 2 جدول ثاني) —
# عمود «نوع سلع الجدول» في شيت إقرار القيمة المضافة. الافتراضي 0، ولا
# يمس حساب الضريبة: النسبة المخزنة على البند تبقى مصدر الحقيقة.

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0089_salesmancommissionsettlement"),
    ]

    operations = [
        migrations.AddField(
            model_name="product",
            name="schedule_goods_type",
            field=models.PositiveSmallIntegerField(
                choices=[(0, "لا يوجد"), (1, "جدول أول"), (2, "جدول ثاني")],
                default=0,
                verbose_name="نوع سلع الجدول (إقرار الضريبة)",
            ),
        ),
    ]
