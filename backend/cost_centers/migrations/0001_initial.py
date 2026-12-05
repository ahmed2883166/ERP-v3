# Generated for ERP-v3 — cost centers (flat list, per company).

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="CostCenter",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("code", models.CharField(max_length=32, verbose_name="الكود")),
                ("name", models.CharField(max_length=255, verbose_name="الاسم")),
                ("is_active", models.BooleanField(default=True, verbose_name="نشط")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="تاريخ الإنشاء")),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="cost_centers",
                        to="core.company",
                        verbose_name="الشركة",
                    ),
                ),
            ],
            options={
                "verbose_name": "مركز تكلفة",
                "verbose_name_plural": "مراكز التكلفة",
                "ordering": ["company", "code"],
                "unique_together": {("company", "code")},
            },
        ),
    ]
