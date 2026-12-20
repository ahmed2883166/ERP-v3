# سداد تأمينات الموظفين للجهة على حركة الدفع نفسها (قرار ٢٠/١٢/٢٠٢٦).
#
# لا مستند سداد منفصل: الجهة والشهر يُكتبان على الحركة، والفرق غير الموزّع
# يُخزَّن عليها ليُقرأ بعد شهور كما وقع. الحراسة في hr.insurance_payments.

from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("treasury", "0013_transfer_foreign_amount"),
    ]

    operations = [
        migrations.AddField(
            model_name="treasurytransaction",
            name="insurance_authority",
            field=models.CharField(blank=True, max_length=160, verbose_name="جهة التأمينات"),
        ),
        migrations.AddField(
            model_name="treasurytransaction",
            name="insurance_period",
            field=models.CharField(blank=True, max_length=7, verbose_name="شهر التأمينات"),
        ),
        migrations.AddField(
            model_name="treasurytransaction",
            name="insurance_unallocated",
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal("0"),
                max_digits=15,
                verbose_name="غير الموزّع من التأمينات",
            ),
        ),
    ]
