from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("medical", "0012_insuranceopeningreceivable")]

    operations = [
        migrations.AddField(
            model_name="insuranceopeningreceivable",
            name="collected_amount",
            field=models.DecimalField(decimal_places=2, default=Decimal("0"), max_digits=15, verbose_name="المحصَّل"),
        ),
        migrations.AlterField(
            model_name="insuranceopeningreceivable",
            name="status",
            field=models.CharField(
                choices=[
                    ("POSTED", "مرحّل"),
                    ("PARTIALLY_COLLECTED", "محصّل جزئيًا"),
                    ("SETTLED", "مسوّاة بالكامل"),
                    ("REVERSED", "معكوس"),
                ],
                default="POSTED",
                max_length=20,
                verbose_name="الحالة",
            ),
        ),
    ]
