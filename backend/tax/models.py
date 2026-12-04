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
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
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


class VatReturn(models.Model):
    """إقرار قيمة مضافة عن فترة شهرية (مفتاح الفترة YYYY-MM)."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        SUBMITTED = "SUBMITTED", "مقدَّم"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="vat_returns",
    )
    period_key = models.CharField("مفتاح الفترة", max_length=16)
    period_start = models.DateField("بداية الفترة")
    period_end = models.DateField("نهاية الفترة")
    status = models.CharField(
        "الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT)
    # أرقام الإقرار (بالعملة الأساسية) — تُملأ تلقائيًا عند الإنشاء.
    output_tax = models.DecimalField(
        "ضريبة المخرجات", max_digits=15, decimal_places=2, default=Decimal("0"))
    input_tax = models.DecimalField(
        "ضريبة المدخلات", max_digits=15, decimal_places=2, default=Decimal("0"))
    # تسوية يدوية موجبة/سالبة مع سبب — تُسجَّل في سجل التدقيق عند التقديم.
    adjustment = models.DecimalField(
        "تسوية", max_digits=15, decimal_places=2, default=Decimal("0"))
    adjustment_reason = models.CharField("سبب التسوية", max_length=300, blank=True)
    net_payable = models.DecimalField(
        "الصافي المستحق (موجب = مستحق، سالب = رصيد دائن)",
        max_digits=15, decimal_places=2, default=Decimal("0"))
    settlement_entry = models.OneToOneField(
        "accounting.JournalEntry", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="قيد التسوية", related_name="vat_return_settlement",
    )
    filed_record = models.OneToOneField(
        "alerts.TaxFilingRecord", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="سجل التقديم", related_name="vat_return",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="أنشأه",
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="قدّمه", related_name="submitted_vat_returns",
    )
    submitted_at = models.DateTimeField("وقت التقديم", null=True, blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "إقرار قيمة مضافة"
        verbose_name_plural = "إقرارات القيمة المضافة"
        unique_together = [("company", "period_key")]
        ordering = ["-period_end"]

    def __str__(self):
        return f"إقرار {self.period_key} — {self.company.name} ({self.get_status_display()})"
