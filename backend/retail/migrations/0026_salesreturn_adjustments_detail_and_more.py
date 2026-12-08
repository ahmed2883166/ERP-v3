from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0025_alter_stockmovement_kind_openingstock"),
    ]

    operations = [
        migrations.AddField(
            model_name="salesinvoiceadjustment",
            name="return_policy",
            field=models.CharField(
                choices=[
                    ("REVERSE_PROPORTIONALLY", "يُعكس بنسبة المرتجع"),
                    ("KEEP", "يبقى ولا يُعكس عند المرتجع"),
                ],
                default="REVERSE_PROPORTIONALLY",
                max_length=24,
                verbose_name="سياسة المرتجع",
            ),
        ),
        migrations.AddField(
            model_name="salesinvoiceadjustmentitem",
            name="return_policy",
            field=models.CharField(
                choices=[
                    ("REVERSE_PROPORTIONALLY", "يُعكس بنسبة المرتجع"),
                    ("KEEP", "يبقى ولا يُعكس عند المرتجع"),
                ],
                default="REVERSE_PROPORTIONALLY",
                max_length=24,
                verbose_name="سياسة المرتجع",
            ),
        ),
        migrations.AddField(
            model_name="salesreturn",
            name="adjustments_detail",
            field=models.JSONField(blank=True, default=list, verbose_name="تفصيل البنود المرنة المعكوسة"),
        ),
        migrations.AddField(
            model_name="salesreturn",
            name="adjustments_tax_total",
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal("0"),
                max_digits=14,
                verbose_name="ضريبة البنود المرنة المعكوسة",
            ),
        ),
        migrations.AddField(
            model_name="salesreturn",
            name="adjustments_total",
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal("0"),
                max_digits=14,
                verbose_name="صافي البنود المرنة المعكوسة",
            ),
        ),
    ]
