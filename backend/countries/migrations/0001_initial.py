"""جداول حزم البلدان — مولّدة من النماذج نفسها (لا فرق بينهما).

الأرقام والقواعد الخاصة بكل بلد كبيانات مؤرَّخة: حزمة بإصدار وتاريخ سريان،
وتحتها إصدارات التأمينات وأكواد الضريبة ونسب الخصم وشجرة الحسابات وقواعد
المرتبات وتقارير البلد وملف الفاتورة الإلكترونية.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="Country",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("code", models.CharField("كود البلد", max_length=2, unique=True)),
                ("name_ar", models.CharField("الاسم بالعربية", max_length=64)),
                ("name_en", models.CharField("الاسم بالإنجليزية", max_length=64, blank=True)),
                ("is_active", models.BooleanField("متاح للاختيار", default=False)),
                (
                    "default_currency",
                    models.ForeignKey(
                        "core.Currency",
                        on_delete=models.PROTECT,
                        verbose_name="العملة الافتراضية",
                        related_name="countries",
                        null=True,
                        blank=True,
                    ),
                ),
                ("sort_order", models.PositiveSmallIntegerField("الترتيب", default=100)),
            ],
            options={
                "verbose_name": "بلد",
                "verbose_name_plural": "البلدان",
                "ordering": ["sort_order", "code"],
            },
        ),
        migrations.CreateModel(
            name="CountryPack",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "country",
                    models.ForeignKey(
                        "countries.Country",
                        on_delete=models.PROTECT,
                        verbose_name="البلد",
                        related_name="packs",
                    ),
                ),
                ("version", models.CharField("إصدار الحزمة", max_length=32)),
                ("effective_from", models.DateField("سارية من")),
                ("effective_to", models.DateField("سارية حتى", null=True, blank=True)),
                (
                    "status",
                    models.CharField(
                        "الحالة",
                        max_length=8,
                        choices=[("draft", "مسودة"), ("active", "سارية"), ("retired", "مسحوبة")],
                        default="active",
                    ),
                ),
                ("source_note", models.CharField("مرجع الأرقام", max_length=300, blank=True)),
            ],
            options={
                "verbose_name": "حزمة بلد",
                "verbose_name_plural": "حزم البلدان",
                "ordering": ["country", "-effective_from"],
                "unique_together": [("country", "version")],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(effective_to__isnull=True)
                        | models.Q(effective_to__gte=models.F("effective_from")),
                        name="ck_country_pack_effective_range",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="PackInsuranceVersion",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "pack",
                    models.ForeignKey(
                        "countries.CountryPack",
                        on_delete=models.CASCADE,
                        verbose_name="الحزمة",
                        related_name="insurance_versions",
                    ),
                ),
                ("valid_from", models.DateField("سارية من")),
                ("valid_to", models.DateField("سارية حتى", null=True, blank=True)),
                ("confirmed", models.BooleanField("مؤكدة قانونًا", default=True)),
                ("source", models.CharField("المصدر", max_length=200, blank=True)),
                ("min_base", models.DecimalField("الحد الأدنى للأجر التأميني", max_digits=14, decimal_places=2)),
                ("max_base", models.DecimalField("الحد الأقصى للأجر التأميني", max_digits=14, decimal_places=2)),
                ("employee_rate", models.DecimalField("نسبة الموظف %", max_digits=6, decimal_places=3, default=0)),
                ("employer_rate", models.DecimalField("نسبة صاحب العمل %", max_digits=6, decimal_places=3, default=0)),
                (
                    "hazard_rate",
                    models.DecimalField(
                        "نسبة الأخطار المهنية %", max_digits=6, decimal_places=3, null=True, blank=True
                    ),
                ),
                (
                    "hazard_min_base",
                    models.DecimalField(
                        "الحد الأدنى لأجر الأخطار", max_digits=14, decimal_places=2, null=True, blank=True
                    ),
                ),
                (
                    "hazard_max_base",
                    models.DecimalField(
                        "الحد الأقصى لأجر الأخطار", max_digits=14, decimal_places=2, null=True, blank=True
                    ),
                ),
            ],
            options={
                "verbose_name": "إصدار تأمينات",
                "verbose_name_plural": "إصدارات التأمينات",
                "ordering": ["pack", "valid_from"],
                "unique_together": [("pack", "valid_from")],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(valid_to__isnull=True) | models.Q(valid_to__gte=models.F("valid_from")),
                        name="ck_pack_insurance_range",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(min_base__gte=0) & models.Q(max_base__gte=models.F("min_base")),
                        name="ck_pack_insurance_base_range",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="PackTaxCode",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "pack",
                    models.ForeignKey(
                        "countries.CountryPack",
                        on_delete=models.CASCADE,
                        verbose_name="الحزمة",
                        related_name="tax_codes",
                    ),
                ),
                ("code", models.CharField("الكود", max_length=32)),
                ("name_ar", models.CharField("الاسم", max_length=128)),
                ("rate", models.DecimalField("النسبة %", max_digits=5, decimal_places=2)),
                ("category", models.CharField("الفئة", max_length=16)),
                ("is_recoverable", models.BooleanField("ضريبة مدخلات قابلة للاسترداد", default=True)),
                ("valid_from", models.DateField("ساري من", null=True, blank=True)),
                ("valid_to", models.DateField("ساري حتى", null=True, blank=True)),
            ],
            options={
                "verbose_name": "كود ضريبي في حزمة",
                "verbose_name_plural": "أكواد ضريبية في الحزم",
                "ordering": ["pack", "rate", "code"],
                "unique_together": [("pack", "code")],
            },
        ),
        migrations.CreateModel(
            name="PackWhtRate",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "pack",
                    models.ForeignKey(
                        "countries.CountryPack",
                        on_delete=models.CASCADE,
                        verbose_name="الحزمة",
                        related_name="wht_rates",
                    ),
                ),
                ("name", models.CharField("الاسم", max_length=128)),
                ("rate", models.DecimalField("النسبة %", max_digits=5, decimal_places=2)),
                ("valid_from", models.DateField("ساري من", null=True, blank=True)),
                ("valid_to", models.DateField("ساري حتى", null=True, blank=True)),
            ],
            options={
                "verbose_name": "نسبة خصم منبع في حزمة",
                "verbose_name_plural": "نسب خصم المنبع في الحزم",
                "ordering": ["pack", "rate", "name"],
                "unique_together": [("pack", "name")],
            },
        ),
        migrations.CreateModel(
            name="PackChartAccount",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "pack",
                    models.ForeignKey(
                        "countries.CountryPack",
                        on_delete=models.CASCADE,
                        verbose_name="الحزمة",
                        related_name="chart_accounts",
                    ),
                ),
                ("code", models.CharField("كود الحساب", max_length=16)),
                ("name_ar", models.CharField("اسم الحساب", max_length=128)),
                ("kind", models.CharField("نوع الحساب", max_length=16)),
                ("statement_class", models.CharField("تصنيف القوائم", max_length=32, blank=True)),
                ("control_role", models.CharField("الدور الرقابي", max_length=32, blank=True)),
                ("sort_order", models.PositiveIntegerField("الترتيب", default=0)),
            ],
            options={
                "verbose_name": "حساب في حزمة",
                "verbose_name_plural": "حسابات الحزم",
                "ordering": ["pack", "code"],
                "unique_together": [("pack", "code")],
            },
        ),
        migrations.CreateModel(
            name="PackPayrollRule",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "pack",
                    models.ForeignKey(
                        "countries.CountryPack",
                        on_delete=models.CASCADE,
                        verbose_name="الحزمة",
                        related_name="payroll_rules",
                    ),
                ),
                ("key", models.CharField("المفتاح", max_length=64)),
                ("value", models.JSONField("القيمة", default=dict)),
                ("valid_from", models.DateField("ساري من")),
                ("valid_to", models.DateField("ساري حتى", null=True, blank=True)),
                ("source_note", models.CharField("المرجع", max_length=300, blank=True)),
            ],
            options={
                "verbose_name": "قاعدة في حزمة",
                "verbose_name_plural": "قواعد الحزم",
                "ordering": ["pack", "key", "valid_from"],
                "unique_together": [("pack", "key", "valid_from")],
            },
        ),
        migrations.CreateModel(
            name="PackReport",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "pack",
                    models.ForeignKey(
                        "countries.CountryPack",
                        on_delete=models.CASCADE,
                        verbose_name="الحزمة",
                        related_name="reports",
                    ),
                ),
                ("report_key", models.CharField("مفتاح التقرير", max_length=64)),
                ("enabled", models.BooleanField("مفعّل", default=True)),
                ("label_ar", models.CharField("الاسم", max_length=128, blank=True)),
                ("params", models.JSONField("وسائط", default=dict, blank=True)),
            ],
            options={
                "verbose_name": "تقرير بلدي",
                "verbose_name_plural": "تقارير البلدان",
                "ordering": ["pack", "report_key"],
                "unique_together": [("pack", "report_key")],
            },
        ),
        migrations.CreateModel(
            name="PackEInvoiceProfile",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "pack",
                    models.ForeignKey(
                        "countries.CountryPack",
                        on_delete=models.CASCADE,
                        verbose_name="الحزمة",
                        related_name="einvoice_profiles",
                    ),
                ),
                ("authority_code", models.CharField("كود الجهة", max_length=16)),
                ("adapter_key", models.CharField("مفتاح الـadapter", max_length=32)),
                ("tax_number_length", models.PositiveSmallIntegerField("طول الرقم الضريبي", default=0)),
                ("tax_number_regex", models.CharField("نمط الرقم الضريبي", max_length=64, blank=True)),
                ("qr_label_ar", models.CharField("تسمية رمز الفاتورة", max_length=64, blank=True)),
                ("payload_version", models.CharField("إصدار الحمولة", max_length=16, blank=True)),
                ("valid_from", models.DateField("ساري من", null=True, blank=True)),
                ("valid_to", models.DateField("ساري حتى", null=True, blank=True)),
            ],
            options={
                "verbose_name": "ملف فاتورة إلكترونية",
                "verbose_name_plural": "ملفات الفواتير الإلكترونية",
                "ordering": ["pack", "authority_code"],
                "unique_together": [("pack", "authority_code")],
            },
        ),
        migrations.CreateModel(
            name="CurrencyFormat",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "currency",
                    models.OneToOneField(
                        "core.Currency",
                        on_delete=models.CASCADE,
                        verbose_name="العملة",
                        related_name="format",
                    ),
                ),
                ("decimal_places", models.PositiveSmallIntegerField("الخانات العشرية", default=2)),
                ("tafqeet_forms", models.JSONField("صيغ النطق", default=dict, blank=True)),
            ],
            options={
                "verbose_name": "شكل عملة",
                "verbose_name_plural": "أشكال العملات",
                "ordering": ["currency__code"],
            },
        ),
    ]
