# الرقم القومي/الجواز على العميل — عمود «ID» في شيت إقرار القيمة المضافة.
# حقل اختياري: الفواتير القائمة لا تتأثر، والفارغ يُصدَّر فارغًا.

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("partners", "0007_customer_merged_at_customer_merged_into_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="customer",
            name="national_id",
            field=models.CharField(
                blank=True,
                max_length=32,
                verbose_name="الرقم القومي / رقم جواز السفر",
            ),
        ),
    ]
