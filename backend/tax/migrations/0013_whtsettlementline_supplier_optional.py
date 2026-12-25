"""سطر تسوية خصم المنبع: المورّد اختياري.

شهادات مقاول الباطن تدخل تقرير خصم المنبع بلا supplier_id (الطرف مقاول)،
فبناء مستند التسوية منها كان يسقط بـ IntegrityError على عمود غير قابل
للفراغ ولا يُنشئ مستندًا ولا سدادًا. العمود يصير اختياريًا، والاسم
المحفوظ في supplier_name يبقى مرجع العرض.
"""

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("tax", "0012_vat_payment_signed_amount"),
    ]

    operations = [
        migrations.AlterField(
            model_name="whtsettlementline",
            name="supplier",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="wht_settlement_lines",
                to="partners.supplier",
                verbose_name="المورّد",
            ),
        ),
        migrations.AlterField(
            model_name="whtsettlementline",
            name="supplier_name",
            field=models.CharField(max_length=255, verbose_name="اسم الطرف"),
        ),
    ]
