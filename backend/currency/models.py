"""نماذج العملات الأجنبية: أسعار الصرف اليدوية حسب التاريخ.

السعر = وحدات العملة الأساسية لكل وحدة من العملة الأجنبية
(مثلًا USD = 48.50 جنيه). الأسعار تُدخل يدويًا من الإدارة —
لا يوجد مصدر أسعار حي في النظام.
"""

from django.conf import settings
from django.db import models


class ExchangeRate(models.Model):
    """سعر صرف عملة أجنبية مقابل عملة الشركة الأساسية، سارٍ من تاريخه."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="exchange_rates",
    )
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        verbose_name="العملة",
        related_name="exchange_rates",
    )
    rate_date = models.DateField("ساري من تاريخ")
    rate = models.DecimalField(
        "سعر الصرف",
        max_digits=14,
        decimal_places=6,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أدخله",
    )
    created_at = models.DateTimeField("تاريخ الإدخال", auto_now_add=True)

    class Meta:
        verbose_name = "سعر صرف"
        verbose_name_plural = "أسعار الصرف"
        unique_together = [("company", "currency", "rate_date")]
        ordering = ["company", "currency", "-rate_date"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rate__gt=0),
                name="ck_exchange_rate_positive",
            ),
        ]

    def __str__(self):
        return f"{self.currency.code} = {self.rate} في {self.rate_date}"
