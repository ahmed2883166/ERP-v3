"""نماذج الضرائب: نسب خصم المنبع وإقرارات القيمة المضافة.

- خصم المنبع: نسبة على فاتورة الشراء (تُخصم من المستحق للمورّد)،
  ونسبة على فاتورة البيع الآجل (يخصمها العميل منا).
- إقرار القيمة المضافة: نموذج عن فترة، يُملأ تلقائيًا من الفواتير
  المرحّلة، ويُراجَع ويُعدَّل قبل التقديم، ثم تُسوَّى نتيجته بقيد.
"""

from decimal import Decimal

from django.conf import settings
from django.db import models


class WithholdingTaxRate(models.Model):
    """نسبة خصم منبع معرَّفة للشركة (قابلة للتعديل والإضافة)."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="wht_rates",
    )
    name = models.CharField("الاسم", max_length=128)
    rate = models.DecimalField("النسبة %", max_digits=5, decimal_places=2)
    is_active = models.BooleanField("نشطة", default=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "نسبة خصم منبع"
        verbose_name_plural = "نسب خصم المنبع"
        unique_together = [("company", "name")]
        ordering = ["rate", "name"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rate__gte=0) & models.Q(rate__lte=100),
                name="ck_wht_rate_range",
            ),
        ]

    def __str__(self):
        return f"{self.name} — {self.rate}%"


# النسب المصرية القياسية (تُبذَر عند أول استخدام لكل شركة).
DEFAULT_WHT_RATES = [
    ("توريدات", Decimal("1")),
    ("خدمات", Decimal("3")),
    ("مهن حرة واستشارات", Decimal("5")),
]


class TaxCode(models.Model):
    """كود ضريبي معرَّف للشركة: معدل + سريان + فئة + قابلية استرداد.

    سطور الفواتير تشير للكود بدل نسبة حرة؛ تغيير سعر ضريبة = تعديل
    الكود (أو إيقافه وإنشاء كود جديد بسريان جديد)، لا تدوير على
    السطور. النسبة المخزنة على كل سطر تظل مصدر الحقيقة لحساب الضريبة
    والتقارير — الكود مرجع وتنظيم، لا بديل عنها.
    """

    class Category(models.TextChoices):
        GENERAL = "GENERAL", "قيمة مضافة عامة"
        ZERO_RATED = "ZERO_RATED", "خاضعة بسعر صفر (تصدير)"
        EXEMPT = "EXEMPT", "معفاة"
        SCHEDULE = "SCHEDULE", "ضريبة جدول"
        OTHER = "OTHER", "أخرى"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="tax_codes",
    )
    code = models.CharField("الكود", max_length=32)
    name = models.CharField("الاسم", max_length=128)
    rate = models.DecimalField("النسبة %", max_digits=5, decimal_places=2)
    category = models.CharField(
        "الفئة",
        max_length=16,
        choices=Category.choices,
        default=Category.GENERAL,
    )
    # ضريبة المدخلات بهذا الكود قابلة للخصم/الاسترداد في الإقرار
    # (مثال: 14% العامة والتصدير بصفر نعم؛ المعفاة وضريبة الجدول لا).
    is_recoverable = models.BooleanField("ضريبة مدخلات قابلة للاسترداد", default=True)
    valid_from = models.DateField("سارٍ من", null=True, blank=True)
    valid_to = models.DateField("سارٍ حتى", null=True, blank=True)
    is_active = models.BooleanField("نشط", default=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "كود ضريبي"
        verbose_name_plural = "أكواد ضريبية"
        unique_together = [("company", "code")]
        ordering = ["rate", "code"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rate__gte=0) & models.Q(rate__lte=100),
                name="ck_tax_code_rate_range",
            ),
            models.CheckConstraint(
                condition=models.Q(valid_to__isnull=True)
                | models.Q(valid_from__isnull=True)
                | models.Q(valid_to__gte=models.F("valid_from")),
                name="ck_tax_code_valid_range",
            ),
        ]

    def __str__(self):
        return f"{self.code} — {self.name} ({self.rate}%)"

    def is_effective_on(self, day) -> bool:
        """هل الكود سارٍ في تاريخ معين (فارغ = مفتوح الطرف)؟"""
        if not self.is_active:
            return False
        if self.valid_from is not None and day < self.valid_from:
            return False
        if self.valid_to is not None and day > self.valid_to:
            return False
        return True

    def effectiveness_error(self, day) -> str | None:
        """سبب عدم سريان الكود في تاريخ معين، أو None إن كان ساريًا."""
        if not self.is_active:
            return f"الكود الضريبي {self.code} غير نشط."
        if self.valid_from is not None and day < self.valid_from:
            return f"الكود الضريبي {self.code} لا يسري قبل {self.valid_from}."
        if self.valid_to is not None and day > self.valid_to:
            return f"الكود الضريبي {self.code} انتهى سريانه في {self.valid_to}."
        return None


# الأكواد المصرية القياسية (قانون القيمة المضافة 67 لسنة 2016):
# 14% السعر العام، وصفر للتصدير (خاضع بسعر صفر — يُسترد معه ضريبة
# المدخلات)، وصفر للمعفى (لا ضريبة ولا استرداد)، و5% ضريبة جدول على
# بعض السلع والخدمات (غير قابلة للخصم كضريبة مدخلات).
# البرنامج القديم (erpsystem) لم يكن فيه جدول أكواد أصلًا — نسبة حرة
# على كل سطر (افتراضي 0)؛ فالقائمة هنا من الممارسة المصرية لا منه.
DEFAULT_TAX_CODES = [
    # (code, name, rate, category, is_recoverable)
    ("VAT-14", "قيمة مضافة عامة 14%", Decimal("14"), TaxCode.Category.GENERAL, True),
    ("VAT-0-EXPORT", "تصدير — خاضعة بسعر صفر", Decimal("0"), TaxCode.Category.ZERO_RATED, True),
    ("VAT-0-EXEMPT", "معفاة من القيمة المضافة", Decimal("0"), TaxCode.Category.EXEMPT, False),
    ("VAT-5-SCHEDULE", "ضريبة جدول 5%", Decimal("5"), TaxCode.Category.SCHEDULE, False),
]


class VatReturn(models.Model):
    """إقرار قيمة مضافة عن فترة شهرية (مفتاح الفترة YYYY-MM)."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        SUBMITTED = "SUBMITTED", "مقدَّم"
        # إقرار مقدَّم لم يُسدد نقدًا لأن رصيد 2100 صفر أو دائن: الضريبة
        # أُلغيت بقيد عكس مستندها. الإقفال إجراء صريح يقرره المحاسب بسبب
        # مكتوب — لا يقع تلقائيًا أبدًا.
        OFFSET = "OFFSET", "مسوّى مقابل رصيد دائن"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="vat_returns",
    )
    period_key = models.CharField("مفتاح الفترة", max_length=16)
    period_start = models.DateField("بداية الفترة")
    period_end = models.DateField("نهاية الفترة")
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT)
    # أرقام الإقرار (بالعملة الأساسية) — تُملأ تلقائيًا عند الإنشاء.
    # الرصيد الافتتاحي: رصيد 2100 قبل أول يوم في الفترة (موجب = دائن لنا
    # علينا يُرحّل من شهور سابقة، سالب = مدين لنا). الرصيد الدائن آخر شهر
    # لا يُسترد تلقائيًا؛ يبقى في 2100 فيدخل افتتاحيًا في إقرار الشهر التالي.
    opening_balance = models.DecimalField("الرصيد الافتتاحي", max_digits=15, decimal_places=2, default=Decimal("0"))
    output_tax = models.DecimalField("ضريبة المخرجات", max_digits=15, decimal_places=2, default=Decimal("0"))
    input_tax = models.DecimalField("ضريبة المدخلات", max_digits=15, decimal_places=2, default=Decimal("0"))
    # حركات 2100 داخل الفترة التي لا تفسّرها الفواتير ولا قيود الإقرار
    # (قيود يدوية: تسويات ضريبية). تُحسب من الدفتر وقت التقديم فتصفّر
    # التسويةُ الحسابَ كاملًا، ويظهر مصدرها صريحًا في الإقرار.
    other_movements = models.DecimalField(
        "حركات أخرى على 2100 داخل الفترة", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    # تسوية يدوية موجبة/سالبة مع سبب — تُسجَّل في سجل التدقيق عند التقديم.
    adjustment = models.DecimalField("تسوية", max_digits=15, decimal_places=2, default=Decimal("0"))
    adjustment_reason = models.CharField("سبب التسوية", max_length=300, blank=True)
    net_payable = models.DecimalField(
        "الصافي المستحق (موجب = مستحق، سالب = رصيد دائن يُرحّل)", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    settlement_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد التسوية",
        related_name="vat_return_settlement",
    )
    # إقفال مقابل رصيد دائن (بلا حركة نقدية): مَن قرره ومتى ولماذا.
    offset_reason = models.CharField("سبب الإقفال مقابل الرصيد الدائن", max_length=300, blank=True)
    offset_settled_at = models.DateTimeField("وقت الإقفال مقابل الرصيد الدائن", null=True, blank=True)
    offset_settled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أقفل الإقرار مقابل الرصيد الدائن",
        related_name="offset_settled_vat_returns",
    )
    filed_record = models.OneToOneField(
        "alerts.TaxFilingRecord",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="سجل التقديم",
        related_name="vat_return",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قدّمه",
        related_name="submitted_vat_returns",
    )
    submitted_at = models.DateTimeField("وقت التقديم", null=True, blank=True)
    # A2: لقطة تفصيلة الأكواد لحظة التقديم (الكود/النسبة/المبلغ/
    # الفئة/قابلية الاسترداد) — قراءة الإقرار المقدَّم منها لا من
    # بطاقة الكود الحالية، فلا يتغير بأثر رجعي عند تعديل الكود.
    code_breakdown_snapshot = models.JSONField("لقطة تفصيلة الأكواد عند التقديم", default=dict, blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "إقرار قيمة مضافة"
        verbose_name_plural = "إقرارات القيمة المضافة"
        unique_together = [("company", "period_key")]
        ordering = ["-period_end"]

    def __str__(self):
        return f"إقرار {self.period_key} — {self.company.name} ({self.get_status_display()})"
