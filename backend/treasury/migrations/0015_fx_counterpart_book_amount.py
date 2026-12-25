from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("treasury", "0014_treasury_opening_fx"),
    ]

    operations = [
        migrations.AddField(
            model_name="treasuryfxtransaction",
            name="counterpart_book_amount",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=15,
                null=True,
                verbose_name="القيمة الدفترية للطرف المقابل",
            ),
        ),
    ]
