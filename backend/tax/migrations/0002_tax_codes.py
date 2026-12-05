# جدول الأكواد الضريبية. حقول tax_code على بنود الفواتير في
# ترحيلات التطبيقات المالكة (retail 0008 و purchasing 0007) — ترحيل
# AddField لا يقبل موديلًا من تطبيق آخر.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tax", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="TaxCode",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("code", models.CharField(max_length=32, verbose_name="الكود")),
                ("name", models.CharField(max_length=128, verbose_name="الاسم")),
                ("rate", models.DecimalField(decimal_places=2, max_digits=5, verbose_name="النسبة %")),
                (
                    "category",
                    models.CharField(
                        choices=[
                            ("GENERAL", "قيمة مضافة عامة"),
                            ("ZERO_RATED", "خاضعة بسعر صفر (تصدير)"),
                            ("EXEMPT", "معفاة"),
                            ("SCHEDULE", "ضريبة جدول"),
                            ("OTHER", "أخرى"),
                        ],
                        default="GENERAL",
                        max_length=16,
                        verbose_name="الفئة",
                    ),
                ),
                ("is_recoverable", models.BooleanField(default=True, verbose_name="ضريبة مدخلات قابلة للاسترداد")),
                ("valid_from", models.DateField(blank=True, null=True, verbose_name="سارٍ من")),
                ("valid_to", models.DateField(blank=True, null=True, verbose_name="سارٍ حتى")),
                ("is_active", models.BooleanField(default=True, verbose_name="نشط")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="تاريخ الإنشاء")),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="tax_codes",
                        to="core.company",
                        verbose_name="الشركة",
                    ),
                ),
            ],
            options={
                "verbose_name": "كود ضريبي",
                "verbose_name_plural": "أكواد ضريبية",
                "ordering": ["rate", "code"],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("rate__gte", 0), ("rate__lte", 100)), name="ck_tax_code_rate_range"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("valid_to__isnull", True),
                            ("valid_from__isnull", True),
                            ("valid_to__gte", models.F("valid_from")),
                            _connector="OR",
                        ),
                        name="ck_tax_code_valid_range",
                    ),
                ],
                "unique_together": {("company", "code")},
            },
        ),
    ]
