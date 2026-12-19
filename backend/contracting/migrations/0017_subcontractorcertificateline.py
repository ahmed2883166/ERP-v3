import django.db.models.deletion
from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("contracting", "0016_material_issue_batch_breakdown"),
    ]

    operations = [
        migrations.CreateModel(
            name="SubcontractorCertificateLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("description", models.CharField(blank=True, max_length=500, verbose_name="البيان")),
                (
                    "quantity",
                    models.DecimalField(decimal_places=3, max_digits=12, verbose_name="الكمية المعتمدة"),
                ),
                (
                    "unit_price",
                    models.DecimalField(
                        decimal_places=2, default=Decimal("0"), max_digits=15, verbose_name="سعر الوحدة"
                    ),
                ),
                (
                    "certificate",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="lines",
                        to="contracting.subcontractorcertificate",
                        verbose_name="الشهادة",
                    ),
                ),
                (
                    "contract_line",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="certificate_lines",
                        to="contracting.subcontractorcontractline",
                        verbose_name="بند عقد مقاول الباطن",
                    ),
                ),
            ],
            options={
                "verbose_name": "بند شهادة مقاول باطن",
                "verbose_name_plural": "بنود شهادات مقاولي الباطن",
                "ordering": ["certificate", "id"],
            },
        ),
    ]
