"""نماذج مطابقة البنك: مطابقة شهرية لحساب بنكي + بنود كشف الحساب
+ بنود معلّقة مرحّلة من مطابقة مكتملة سابقة.

المطابقة لا ترحّل أي قيد أبدًا — هي مطابقة فقط بين كشف البنك ودفاتر
الشركة، وأي فرق يمنع الإكمال حتى يُسجَّل سببه في الدفاتر أولًا.
"""

from django.conf import settings
from django.db import models


class BankReconciliation(models.Model):
    """مطابقة بنك شهرية لحساب خزينة بنكي واحد."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        COMPLETED = "COMPLETED", "مكتملة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="bank_reconciliations",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب البنك",
        related_name="reconciliations",
    )
    year = models.PositiveIntegerField("السنة")
    month = models.PositiveSmallIntegerField("الشهر")
    statement_balance = models.DecimalField(
        "رصيد كشف البنك",
        max_digits=15,
        decimal_places=2,
    )
    status = models.CharField(
        "الحالة",
        max_length=16,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    # لقطة أرصدة لحظة الإكمال (تُحفظ ولا تُعاد حساباتها بعد القفل).
    book_balance = models.DecimalField(
        "الرصيد الدفتري عند الإكمال",
        max_digits=15,
        decimal_places=2,
        null=True,
        blank=True,
    )
    adjusted_balance = models.DecimalField(
        "الرصيد المعدّل عند الإكمال",
        max_digits=15,
        decimal_places=2,
        null=True,
        blank=True,
    )
    difference = models.DecimalField(
        "الفرق عند الإكمال",
        max_digits=15,
        decimal_places=2,
        null=True,
        blank=True,
    )
    completed_at = models.DateTimeField("وقت الإكمال", null=True, blank=True)
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أكملها",
        related_name="completed_reconciliations",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
        related_name="created_reconciliations",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مطابقة بنك"
        verbose_name_plural = "مطابقات البنك"
        unique_together = [("company", "treasury_account", "year", "month")]
        ordering = ["-year", "-month", "-id"]

    def __str__(self):
        return f"مطابقة {self.treasury_account.name} {self.year}/{self.month:02d} ({self.get_status_display()})"

    @property
    def period_start(self):
        import datetime

        return datetime.date(self.year, self.month, 1)

    @property
    def period_end(self):
        import calendar
        import datetime

        last = calendar.monthrange(self.year, self.month)[1]
        return datetime.date(self.year, self.month, last)


class StatementLine(models.Model):
    """بند من كشف البنك (يُدخل يدويًا): إيداع موجب / سحب سالب.

    يُطابَق اختياريًا بقيد دفتري (matched_entry)؛ البند غير المطابَق
    بند في الكشف بلا أثر في الدفاتر — يظهر في الفرق ويمنع الإكمال
    حتى يُسجَّل في الدفاتر أولًا.
    """

    reconciliation = models.ForeignKey(
        BankReconciliation,
        on_delete=models.CASCADE,
        verbose_name="المطابقة",
        related_name="statement_lines",
    )
    line_date = models.DateField("التاريخ")
    description = models.CharField("البيان", max_length=500, blank=True)
    amount = models.DecimalField(
        "المبلغ (موجب = إيداع، سالب = سحب)",
        max_digits=15,
        decimal_places=2,
    )
    matched_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد الدفتري المطابَق",
        related_name="statement_matches",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "بند كشف بنك"
        verbose_name_plural = "بنود كشف البنك"
        ordering = ["line_date", "id"]
        # قيد دفتري واحد يُطابَق ببند كشف واحد داخل المطابقة نفسها.
        constraints = [
            models.UniqueConstraint(
                fields=["reconciliation", "matched_entry"],
                name="recon_unique_match_per_entry",
            ),
        ]

    def __str__(self):
        return f"{self.line_date} — {self.amount} ({self.description})"


class CarriedOutstanding(models.Model):
    """بند معلّق مرحّل: قيد دفتري لم يُطابَق عند إكمال مطابقة،
    فينتقل كمعلّق افتتاحي إلى المطابقة التالية للحساب نفسه —
    لا يُسقَط بصمت أبدًا."""

    class Kind(models.TextChoices):
        DEPOSIT_IN_TRANSIT = "DEPOSIT_IN_TRANSIT", "إيداع بالطريق"
        OUTSTANDING_CHEQUE = "OUTSTANDING_CHEQUE", "شيك معلّق (سحب لم يصفَّ)"

    reconciliation = models.ForeignKey(
        BankReconciliation,
        on_delete=models.CASCADE,
        verbose_name="المطابقة التي رحّلته",
        related_name="carried_items",
    )
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        verbose_name="القيد الدفتري",
        related_name="carried_reconciliations",
    )
    amount = models.DecimalField(
        "المبلغ (موقَّع: مدين − دائن على حساب البنك)",
        max_digits=15,
        decimal_places=2,
    )
    kind = models.CharField("النوع", max_length=24, choices=Kind.choices)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "بند معلّق مرحّل"
        verbose_name_plural = "بنود معلّقة مرحّلة"
        ordering = ["journal_entry__entry_date", "id"]

    def __str__(self):
        return f"{self.get_kind_display()} {self.amount} — {self.journal_entry.number}"
