"""نماذج مركز التنبيهات والتقويم الضريبي.

التنبيهات نفسها تُحسب عند القراءة من البيانات الموجودة (لا مهام خلفية
ولا بريد) — انظر alerts/services.py::collect_alerts. هنا فقط إعدادات
التقويم الضريبي وسجلات تقديم الإقرارات.
"""

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class TaxFilingSetting(models.Model):
    """إعداد التقويم الضريبي للشركة: دورية التقديم ويوم الاستحقاق.

    الافتراضي: إقرار شهري مستحق يوم 15 من الشهر التالي — يغيّره المدير.
    """

    class Frequency(models.TextChoices):
        MONTHLY = "monthly", "شهري"
        QUARTERLY = "quarterly", "ربع سنوي"
        ANNUAL = "annual", "سنوي"

    company = models.OneToOneField(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="tax_filing_setting",
    )
    frequency = models.CharField("الدورية", max_length=16, choices=Frequency.choices, default=Frequency.MONTHLY)
    # الحد 1..28: الحساب كان يقلم أي قيمة أعلى إلى 28 بصمت، فيُحفظ 31 ويُستعمل 28
    # (تقرير 16 ديسمبر، البند ٩٤). الآن تُرفض القيمة خارج المدى برسالة واضحة.
    due_day = models.PositiveIntegerField(
        "يوم الاستحقاق من شهر الاستحقاق",
        default=15,
        validators=[MinValueValidator(1), MaxValueValidator(28)],
    )
    enabled = models.BooleanField("مفعّل", default=True)
    updated_at = models.DateTimeField("آخر تحديث", auto_now=True)

    class Meta:
        verbose_name = "إعداد التقويم الضريبي"
        verbose_name_plural = "إعدادات التقويم الضريبي"

    def __str__(self):
        return f"تقويم ضريبي {self.company.name} — {self.get_frequency_display()}"


class TaxFilingRecord(models.Model):
    """إقرار ضريبي قُدِّم عن فترة — وجوده يوقف تنبيه تلك الفترة."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="tax_filings",
    )
    period_key = models.CharField("مفتاح الفترة", max_length=16)
    period_start = models.DateField("بداية الفترة")
    period_end = models.DateField("نهاية الفترة")
    due_date = models.DateField("تاريخ الاستحقاق")
    filed_at = models.DateTimeField("وقت التقديم", auto_now_add=True)
    filed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قدّمه",
    )
    notes = models.CharField("ملاحظات", max_length=300, blank=True)

    class Meta:
        verbose_name = "إقرار ضريبي مقدَّم"
        verbose_name_plural = "الإقرارات الضريبية المقدمة"
        unique_together = [("company", "period_key")]
        ordering = ["-period_end"]

    def __str__(self):
        return f"إقرار {self.period_key} — {self.company.name}"
