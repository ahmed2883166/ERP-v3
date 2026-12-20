# شيك التأمينات: الجهة والشهر على الشيك قبل صرفه، والفرق غير الموزّع
# يُنسخ عليه وقت الصرف للعرض (قرار ٢٠/١٢/٢٠٢٦).

from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("cheques", "0011_cheque_post_dated_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="cheque",
            name="insurance_authority",
            field=models.CharField(blank=True, max_length=160, verbose_name="جهة التأمينات"),
        ),
        migrations.AddField(
            model_name="cheque",
            name="insurance_period",
            field=models.CharField(blank=True, max_length=7, verbose_name="شهر التأمينات"),
        ),
        migrations.AddField(
            model_name="cheque",
            name="insurance_unallocated",
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal("0"),
                max_digits=15,
                verbose_name="غير الموزّع من التأمينات",
            ),
        ),
    ]
