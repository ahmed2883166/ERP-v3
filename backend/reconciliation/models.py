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

    يُطابَق اختياريًا بقيد دفتري (matched_entry) أو بتوزيعات مطابقة؛
    البند غير المطابَق (كليًا أو جزئيًا) بند في الكشف بلا أثر في
    الدفاتر — يمنع الإكمال حتى يُطابَق أو يُسجَّل في الدفاتر أولًا،
    حتى لو كان صافي الفرق صفرًا. الفرق نفسه يُحسب من رصيد الكشف
    المُدخل وليس من مجموع البنود.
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
    # مرجع البنك (رقم شيك/تحويل) — جزء من مفتاح كشف التكرار عند
    # الاستيراد: (التاريخ + المبلغ + المرجع).
    reference = models.CharField("مرجع البنك", max_length=128, blank=True, db_index=True)
    source = models.CharField(
        "المصدر",
        max_length=8,
        choices=[("MANUAL", "إدخال يدوي"), ("CSV", "استيراد CSV")],
        default="MANUAL",
    )
    import_batch = models.CharField("دفعة الاستيراد", max_length=64, blank=True, db_index=True)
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

    @property
    def matched_total(self):
        """مجموع ما طُوبق من البند (موقَّع): التوزيعات + المطابقة المفردة.

        البند القديم ذو matched_entry مطابَق بالكامل كما كان، فلا يُقرأ
        كجزئي بعد هذا التغيير (بلا أي هجرة بيانات).
        """
        from decimal import Decimal

        if self.matched_entry_id:
            return Decimal(self.amount)
        total = Decimal("0")
        for alloc in self.match_allocations.all():
            total += alloc.amount
        return total.quantize(Decimal("0.01"))

    @property
    def match_status(self):
        """حالة المطابقة المشتقة: غير مطابَق / جزئي / كامل."""
        total = self.matched_total
        if total == 0:
            return "UNMATCHED"
        if abs(total) >= abs(self.amount):
            return "MATCHED"
        return "PARTIALLY_MATCHED"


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


class StatementMatchAllocation(models.Model):
    """توزيع مطابقة: جزء (موقَّع) من بند كشف واحد على قيد دفتري واحد.

    يسمح بأن يُطابَق بند كشف واحد بعدة بنود دفترية (مثلًا إيداع مجمّع
    يقابل عدة إيصالات)، وأن يُطابَق القيد الدفتري جزئيًا. المبلغ
    موقَّع بنفس إشارة بند الكشف والقيد، ولا يتجاوز المتبقي من أيٍّ
    منهما (يُتحقق في الخدمة). المطابقة لا ترحّل أي قيد أبدًا.
    البنود القديمة ذات matched_entry تبقى مطابقة كاملة كما كانت.
    """

    statement_line = models.ForeignKey(
        StatementLine,
        on_delete=models.CASCADE,
        verbose_name="بند الكشف",
        related_name="match_allocations",
    )
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        verbose_name="القيد الدفتري",
        related_name="statement_match_allocations",
    )
    amount = models.DecimalField(
        "المبلغ المخصَّص (موقَّع)",
        max_digits=15,
        decimal_places=2,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أكّدها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "توزيع مطابقة بند كشف"
        verbose_name_plural = "توزيعات مطابقة بنود الكشف"
        ordering = ["statement_line", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["statement_line", "journal_entry"],
                name="recon_unique_allocation_line_entry",
            ),
            models.CheckConstraint(
                condition=~models.Q(amount=0),
                name="ck_recon_allocation_nonzero",
            ),
        ]

    def __str__(self):
        return f"{self.statement_line_id} ← {self.journal_entry.number}: {self.amount}"


class StatementImportMapping(models.Model):
    """ملف تعيين أعمدة كشف بنكي CSV محفوظ (قابل لإعادة الاستخدام).

    mapping: {"date": "التاريخ"|0, "description": ..., "amount": ...,
    "debit": ..., "credit": ..., "reference": ...} — اسم عمود في
    الترويسة أو رقم عمود (0-based). إما amount موقَّع، أو debit/credit.
    """

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="statement_import_mappings",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        verbose_name="حساب البنك",
        related_name="statement_import_mappings",
    )
    name = models.CharField("الاسم", max_length=128)
    mapping = models.JSONField("تعيين الأعمدة", default=dict)
    delimiter = models.CharField("الفاصل", max_length=4, default=",")
    date_format = models.CharField("صيغة التاريخ", max_length=32, blank=True)
    has_header = models.BooleanField("يوجد سطر ترويسة", default=True)
    # debit_is_negative: عمود السحب/المدين في كشف البنك يُخزَّن سالبًا.
    debit_is_negative = models.BooleanField("السحب سالب", default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "تعيين أعمدة استيراد كشف"
        verbose_name_plural = "تعيينات أعمدة استيراد الكشوف"
        ordering = ["name", "id"]
        unique_together = [("company", "treasury_account", "name")]

    def __str__(self):
        return self.name
