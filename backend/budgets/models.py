"""نماذج موازنات الشركة: مبلغ مخطط لكل حساب ولكل شهر من السنة المالية."""

from decimal import Decimal

from django.db import models

# أقصى مبلغ في سطر موازنة: max_digits=15 وdecimal_places=2 → 13 خانة صحيحة.
MAX_BUDGET_AMOUNT = Decimal("9999999999999.99")


class BudgetLine(models.Model):
    """سطر موازنة: مبلغ مخطط لحساب في شهر من السنة المالية."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="budget_lines",
    )
    fiscal_year = models.ForeignKey(
        "core.FiscalYear",
        on_delete=models.CASCADE,
        verbose_name="السنة المالية",
        related_name="budget_lines",
    )
    # الحذف محمي: CASCADE كان يمحو تاريخ موازنة الحساب مع الحساب، فتتغيّر
    # تقارير سنوات سابقة بلا أثر (BG-11). حساب له سطر موازنة يُعطَّل لا يُحذف.
    account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="الحساب",
        related_name="budget_lines",
    )
    month = models.PositiveIntegerField("الشهر (1-12)")
    amount = models.DecimalField("المبلغ المخطط", max_digits=15, decimal_places=2, default=Decimal("0"))

    class Meta:
        verbose_name = "سطر موازنة"
        verbose_name_plural = "موازنات الشركة"
        unique_together = [("company", "fiscal_year", "account", "month")]
        ordering = ["fiscal_year", "account__code", "month"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(month__gte=1) & models.Q(month__lte=12),
                name="ck_budget_month_range",
            ),
        ]

    def __str__(self):
        return f"{self.fiscal_year.name} — {self.account.code} — شهر {self.month}: {self.amount}"
