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
    # نطاق السطر (بند ١٥٣): فراغ = مستوى الشركة (كل الفروع / كل المراكز)،
    # وهو معنى كل سطر قائم قبل الهجرة فلا يتغيّر أي رقم. سطر بفرع يحكم
    # فرعه فقط، وسطر بمركز تكلفة يحكم مركزه فقط — والأخص أولًا.
    # الحذف محمي: سطر موازنة تاريخ سنة مالية لا يُمسح بحذف فرع أو مركز.
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="budget_lines",
    )
    cost_center = models.ForeignKey(
        "cost_centers.CostCenter",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مركز التكلفة",
        related_name="budget_lines",
    )

    class Meta:
        verbose_name = "سطر موازنة"
        verbose_name_plural = "موازنات الشركة"
        ordering = ["fiscal_year", "account__code", "month"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(month__gte=1) & models.Q(month__lte=12),
                name="ck_budget_month_range",
            ),
            # التفرّد بالبُعدين الجديدين. `nulls_distinct=False` ضروري: في
            # PostgreSQL اعتبار NULL مختلفًا كان يسمح بسطرين متطابقين على
            # مستوى الشركة لنفس الحساب والشهر.
            models.UniqueConstraint(
                fields=["company", "fiscal_year", "account", "month", "branch", "cost_center"],
                name="uniq_budget_line_scope",
                nulls_distinct=False,
            ),
        ]

    def __str__(self):
        return f"{self.fiscal_year.name} — {self.account.code} — شهر {self.month}: {self.amount}"


class BudgetLineRevision(models.Model):
    """نسخة من تعديل سطر موازنة: من كم إلى كم، من عدّله ومتى ولماذا (بند ١٥٩).

    الموازنة رقم معلن يُقارَن به الصرف، فتعديله بعد الترحيل يغيّر الحكم على
    قيود سبق أن مرّت: رفع السقف بعد تجاوز يمحو التجاوز من التقرير. النسخة
    تُبقي الأثر كاملًا (المبلغ قبل وبعد، الفاعل، الوقت، السبب)، فيبقى تعديل
    الموازنة رجعيًا مرئيًا لا صامتًا. لا قفل يمنع التعديل — القرار تعديل
    مشروع بشرط الأثر، لا منع.
    """

    class Source(models.TextChoices):
        GRID = "grid", "شبكة الموازنة"
        API = "api", "شاشة السطر"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="budget_revisions",
    )
    fiscal_year = models.ForeignKey(
        "core.FiscalYear",
        on_delete=models.CASCADE,
        verbose_name="السنة المالية",
        related_name="budget_revisions",
    )
    account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="الحساب",
        related_name="budget_revisions",
    )
    month = models.PositiveIntegerField("الشهر (1-12)")
    # نطاق السطر وقت التعديل — النسخة تحمل نطاقها، فتعديل سطر فرع لا
    # يُقرأ كتعديل على سطر الشركة.
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="budget_revisions",
    )
    cost_center = models.ForeignKey(
        "cost_centers.CostCenter",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مركز التكلفة",
        related_name="budget_revisions",
    )
    # None في `old_amount` = إنشاء سطر، وفي `new_amount` = حذف سطر.
    old_amount = models.DecimalField("المبلغ قبل", max_digits=15, decimal_places=2, null=True, blank=True)
    new_amount = models.DecimalField("المبلغ بعد", max_digits=15, decimal_places=2, null=True, blank=True)
    reason = models.CharField("سبب التعديل", max_length=255, blank=True)
    changed_by = models.ForeignKey(
        "core.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="عدّله",
        related_name="budget_revisions",
    )
    changed_at = models.DateTimeField("وقت التعديل", auto_now_add=True)
    source = models.CharField("المصدر", max_length=16, choices=Source.choices, default=Source.API)

    class Meta:
        verbose_name = "نسخة تعديل موازنة"
        verbose_name_plural = "نسخ تعديل الموازنات"
        ordering = ["fiscal_year", "account__code", "month", "changed_at"]
        indexes = [
            models.Index(fields=["company", "fiscal_year", "account", "month"], name="budget_rev_scope_idx"),
        ]

    def __str__(self):
        return f"{self.account_id} — شهر {self.month}: {self.old_amount} ← {self.new_amount}"
