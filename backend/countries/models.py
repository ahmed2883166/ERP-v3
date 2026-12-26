"""نماذج حزم البلدان.

جدولان مستقلان عن الشركة (مرجع عام لكل الشركات، مثل `hr.TaxTable`):
  * `Country` — البلدان المعروفة، ومنها قائمة البلدان القابلة للاختيار.
  * `CountryPack` — حزمة أرقام بلد بإصدار وتاريخ سريان، وصفوفها تحته.

والقاعدة: أي رقم يخص بلدًا يُقرأ من الحزمة **بتاريخ**، وليس من ثابت في
الكود. القيم نفسها اليوم مطابقة للأرقام القائمة في الكود (تأمينات مصر،
شرائح قانون 7/2024، أكواد القيمة المضافة، دليل الحسابات) — النقل بلا تغيير
سلوك، والفرق أن مصدرها أصبح صفًّا مؤرَّخًا.
"""

from django.db import models


class Country(models.Model):
    """بلد معروف في النظام.

    `is_active` = متاح للاختيار في شاشة الشركة. البلد يُفتح بعد وجود حزمة
    نشطة له (انظر `countries.services.selectable_countries`)، فلا تُنشأ شركة
    على بلد بلا قواعد. البلدان المكتوبة في `core.country_features` أوسع من
    هذا الجدول عمدًا: بنود مثل الزكاة معرَّفة لكل الخليج حتى تعمل فور إضافة
    حزمة بلده.
    """

    code = models.CharField("كود البلد", max_length=2, unique=True)
    name_ar = models.CharField("الاسم بالعربية", max_length=64)
    name_en = models.CharField("الاسم بالإنجليزية", max_length=64, blank=True)
    is_active = models.BooleanField("متاح للاختيار", default=False)
    default_currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        verbose_name="العملة الافتراضية",
        related_name="countries",
        null=True,
        blank=True,
    )
    sort_order = models.PositiveSmallIntegerField("الترتيب", default=100)

    class Meta:
        verbose_name = "بلد"
        verbose_name_plural = "البلدان"
        ordering = ["sort_order", "code"]

    def __str__(self):
        return f"{self.code} — {self.name_ar}"


class CountryPack(models.Model):
    """حزمة أرقام بلد: إصدار كامل بتاريخ سريان.

    تعديل قانون = إصدار جديد بتاريخ سريان جديد، والقديم يُقفل بـ`effective_to`
    أو يُسحب بحالة `retired`. لا كتابة فوق إصدار سارٍ: الشركة التي احتسبت
    مرتباتها على أرقام إصدار تظل قادرة على إعادة إنتاجها.
    """

    class Status(models.TextChoices):
        DRAFT = "draft", "مسودة"
        ACTIVE = "active", "سارية"
        RETIRED = "retired", "مسحوبة"

    country = models.ForeignKey(
        "countries.Country",
        on_delete=models.PROTECT,
        verbose_name="البلد",
        related_name="packs",
    )
    version = models.CharField("إصدار الحزمة", max_length=32)
    effective_from = models.DateField("سارية من")
    effective_to = models.DateField("سارية حتى", null=True, blank=True)
    status = models.CharField("الحالة", max_length=8, choices=Status.choices, default=Status.ACTIVE)
    source_note = models.CharField("مرجع الأرقام", max_length=300, blank=True)

    class Meta:
        verbose_name = "حزمة بلد"
        verbose_name_plural = "حزم البلدان"
        ordering = ["country", "-effective_from"]
        unique_together = [("country", "version")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=models.F("effective_from")),
                name="ck_country_pack_effective_range",
            ),
        ]

    def __str__(self):
        return f"{self.country_id} {self.version}"


class PackInsuranceVersion(models.Model):
    """إصدار أرقام التأمينات الاجتماعية لبلد: قاعدة ونسب، بتاريخ سريان.

    مصر: موظف 11% وصاحب عمل 18.75% على قاعدة 2700–16700 (أرقام 2026).
    السعودية: معاش + ساند + أخطار، وأرقام المقيم مختلفة (`hazard_*`).
    `confirmed=False` تعني أرقامًا غير مؤكدة قانونًا، والحساب يكمل بها
    ويعلن حالته (`carried_forward`) بدل أن يوقف الرواتب.
    """

    pack = models.ForeignKey(
        "countries.CountryPack",
        on_delete=models.CASCADE,
        verbose_name="الحزمة",
        related_name="insurance_versions",
    )
    valid_from = models.DateField("سارية من")
    valid_to = models.DateField("سارية حتى", null=True, blank=True)
    confirmed = models.BooleanField("مؤكدة قانونًا", default=True)
    source = models.CharField("المصدر", max_length=200, blank=True)
    min_base = models.DecimalField("الحد الأدنى للأجر التأميني", max_digits=14, decimal_places=2)
    max_base = models.DecimalField("الحد الأقصى للأجر التأميني", max_digits=14, decimal_places=2)
    employee_rate = models.DecimalField("نسبة الموظف %", max_digits=6, decimal_places=3, default=0)
    employer_rate = models.DecimalField("نسبة صاحب العمل %", max_digits=6, decimal_places=3, default=0)
    hazard_rate = models.DecimalField("نسبة الأخطار المهنية %", max_digits=6, decimal_places=3, null=True, blank=True)
    hazard_min_base = models.DecimalField(
        "الحد الأدنى لأجر الأخطار", max_digits=14, decimal_places=2, null=True, blank=True
    )
    hazard_max_base = models.DecimalField(
        "الحد الأقصى لأجر الأخطار", max_digits=14, decimal_places=2, null=True, blank=True
    )

    class Meta:
        verbose_name = "إصدار تأمينات"
        verbose_name_plural = "إصدارات التأمينات"
        ordering = ["pack", "valid_from"]
        unique_together = [("pack", "valid_from")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(valid_to__isnull=True) | models.Q(valid_to__gte=models.F("valid_from")),
                name="ck_pack_insurance_range",
            ),
            models.CheckConstraint(
                condition=models.Q(min_base__gte=0) & models.Q(max_base__gte=models.F("min_base")),
                name="ck_pack_insurance_base_range",
            ),
        ]

    def __str__(self):
        return f"{self.pack_id} — {self.valid_from}"


class PackTaxCode(models.Model):
    """كود ضريبي قياسي في حزمة بلد (يُبذر لكل شركة من البلد نفسه).

    مصر: 14% عام قابل للخصم، صفر للتصدير قابل للاسترداد، صفر للمعفاة، 5%
    جدول غير قابلة للخصم (قانون القيمة المضافة 67/2016).
    """

    pack = models.ForeignKey(
        "countries.CountryPack",
        on_delete=models.CASCADE,
        verbose_name="الحزمة",
        related_name="tax_codes",
    )
    code = models.CharField("الكود", max_length=32)
    name_ar = models.CharField("الاسم", max_length=128)
    rate = models.DecimalField("النسبة %", max_digits=5, decimal_places=2)
    category = models.CharField("الفئة", max_length=16)
    is_recoverable = models.BooleanField("ضريبة مدخلات قابلة للاسترداد", default=True)
    valid_from = models.DateField("ساري من", null=True, blank=True)
    valid_to = models.DateField("ساري حتى", null=True, blank=True)

    class Meta:
        verbose_name = "كود ضريبي في حزمة"
        verbose_name_plural = "أكواد ضريبية في الحزم"
        ordering = ["pack", "rate", "code"]
        unique_together = [("pack", "code")]

    def __str__(self):
        return f"{self.code} — {self.name_ar} ({self.rate}%)"


class PackWhtRate(models.Model):
    """نسبة خصم منبع قياسية في حزمة بلد (مصر: 1% / 3% / 5%)."""

    pack = models.ForeignKey(
        "countries.CountryPack",
        on_delete=models.CASCADE,
        verbose_name="الحزمة",
        related_name="wht_rates",
    )
    name = models.CharField("الاسم", max_length=128)
    rate = models.DecimalField("النسبة %", max_digits=5, decimal_places=2)
    valid_from = models.DateField("ساري من", null=True, blank=True)
    valid_to = models.DateField("ساري حتى", null=True, blank=True)

    class Meta:
        verbose_name = "نسبة خصم منبع في حزمة"
        verbose_name_plural = "نسب خصم المنبع في الحزم"
        ordering = ["pack", "rate", "name"]
        unique_together = [("pack", "name")]

    def __str__(self):
        return f"{self.name} — {self.rate}%"


class PackChartAccount(models.Model):
    """حساب في دليل الحسابات الافتراضي لبلد (الكود والاسم والنوع).

    الشجرة هي نفس الأكواد في كل بلد (73 حسابًا اليوم) والأسماء تأتي من
    الحزمة: شجرة سعودية بأسماء سعودية على نفس الأكواد، فتبقى التقارير
    والمقارنة بين الشركات ممكنة. تصنيف القوائم يُشتق عند البذر بنفس دالة
    البذر القائمة (`accounting.statement_class.derive_statement_class`)،
    فلا يختلف حساب جديد عن قديم.
    """

    pack = models.ForeignKey(
        "countries.CountryPack",
        on_delete=models.CASCADE,
        verbose_name="الحزمة",
        related_name="chart_accounts",
    )
    code = models.CharField("كود الحساب", max_length=16)
    name_ar = models.CharField("اسم الحساب", max_length=128)
    kind = models.CharField("نوع الحساب", max_length=16)
    statement_class = models.CharField("تصنيف القوائم", max_length=32, blank=True)
    control_role = models.CharField("الدور الرقابي", max_length=32, blank=True)
    sort_order = models.PositiveIntegerField("الترتيب", default=0)

    class Meta:
        verbose_name = "حساب في حزمة"
        verbose_name_plural = "حسابات الحزم"
        ordering = ["pack", "code"]
        unique_together = [("pack", "code")]

    def __str__(self):
        return f"{self.code} — {self.name_ar}"


class PackPayrollRule(models.Model):
    """قاعدة عمل/مرتبات في حزمة بلد، بقيمة JSON وتاريخ سريان.

    القواعد التي لها أعمدة حقيقية لها جداولها (`PackInsuranceVersion`، وجدول
    ضريبة الدخل `hr.TaxTableVersion`). هذا الجدول للقواعد المفردة أو ذات شكل
    خاص: سن التقاعد، أيام الإجازة وعتبتها، نسب المرضي، أنواع العقود، يوم
    الراحة، طول الآيبان، مكافأة نهاية الخدمة.

    القيمة JSON لأن شكل كل قاعدة مختلف، والمفتاح (`key`) هو الاسم الذي
    يقرأه المحرك.
    """

    pack = models.ForeignKey(
        "countries.CountryPack",
        on_delete=models.CASCADE,
        verbose_name="الحزمة",
        related_name="payroll_rules",
    )
    key = models.CharField("المفتاح", max_length=64)
    value = models.JSONField("القيمة", default=dict)
    valid_from = models.DateField("ساري من")
    valid_to = models.DateField("ساري حتى", null=True, blank=True)
    source_note = models.CharField("المرجع", max_length=300, blank=True)

    class Meta:
        verbose_name = "قاعدة في حزمة"
        verbose_name_plural = "قواعد الحزم"
        ordering = ["pack", "key", "valid_from"]
        unique_together = [("pack", "key", "valid_from")]

    def __str__(self):
        return f"{self.key} — {self.valid_from}"


class PackReport(models.Model):
    """تقرير بلدي: مفعّل لبلد أم لا، واسمه ووسائطه.

    إقرار القيمة المضافة المصرية تقرير مصري (بند `vat_return`)، وتقرير
    التأمينات اسم جهته يختلف بين البلدين. تعطيل تقرير لبلد = صف واحد، لا
    شرط في الكود.
    """

    pack = models.ForeignKey(
        "countries.CountryPack",
        on_delete=models.CASCADE,
        verbose_name="الحزمة",
        related_name="reports",
    )
    report_key = models.CharField("مفتاح التقرير", max_length=64)
    enabled = models.BooleanField("مفعّل", default=True)
    label_ar = models.CharField("الاسم", max_length=128, blank=True)
    params = models.JSONField("وسائط", default=dict, blank=True)

    class Meta:
        verbose_name = "تقرير بلدي"
        verbose_name_plural = "تقارير البلدان"
        ordering = ["pack", "report_key"]
        unique_together = [("pack", "report_key")]

    def __str__(self):
        return f"{self.report_key} — {self.pack_id}"


class PackEInvoiceProfile(models.Model):
    """ملف الفاتورة الإلكترونية لبلد: الجهة واسم الـadapter وأرقام التحقق.

    `adapter_key` يشير إلى كود موجود في `integrations` (`eta` أو `zatca`).
    منظومة بلد جديدة بواجهة مختلفة تحتاج adapter جديدًا بالكود: استثناء
    مكتوب على قاعدة «دولة جديدة بلا كود»، لأن صيغة المستند وختمه تخص
    الجهة نفسها.
    """

    pack = models.ForeignKey(
        "countries.CountryPack",
        on_delete=models.CASCADE,
        verbose_name="الحزمة",
        related_name="einvoice_profiles",
    )
    authority_code = models.CharField("كود الجهة", max_length=16)
    adapter_key = models.CharField("مفتاح الـadapter", max_length=32)
    tax_number_length = models.PositiveSmallIntegerField("طول الرقم الضريبي", default=0)
    tax_number_regex = models.CharField("نمط الرقم الضريبي", max_length=64, blank=True)
    qr_label_ar = models.CharField("تسمية رمز الفاتورة", max_length=64, blank=True)
    payload_version = models.CharField("إصدار الحمولة", max_length=16, blank=True)
    valid_from = models.DateField("ساري من", null=True, blank=True)
    valid_to = models.DateField("ساري حتى", null=True, blank=True)

    class Meta:
        verbose_name = "ملف فاتورة إلكترونية"
        verbose_name_plural = "ملفات الفواتير الإلكترونية"
        ordering = ["pack", "authority_code"]
        unique_together = [("pack", "authority_code")]

    def __str__(self):
        return f"{self.authority_code} — {self.pack_id}"


class CurrencyFormat(models.Model):
    """شكل عرض العملة: الخانات العشرية وصيغ النطق (تفقيط).

    تُستخدم في العرض والطباعة والتقريب فقط. **أعمدة المبالغ في قاعدة
    البيانات تبقى بخانتين** — تغييرها قرار منفصل (مخاطرة على البيانات
    والنسخ الاحتياطي)، فلا يمسّ هذا الجدول أي حساب مخزَّن.
    """

    currency = models.OneToOneField(
        "core.Currency",
        on_delete=models.CASCADE,
        verbose_name="العملة",
        related_name="format",
    )
    decimal_places = models.PositiveSmallIntegerField("الخانات العشرية", default=2)
    tafqeet_forms = models.JSONField("صيغ النطق", default=dict, blank=True)

    class Meta:
        verbose_name = "شكل عملة"
        verbose_name_plural = "أشكال العملات"
        ordering = ["currency__code"]

    def __str__(self):
        return f"{self.currency_id} — {self.decimal_places}"
