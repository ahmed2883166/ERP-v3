"""نماذج العهد — مبلغ يُصرف لموظف ليصرفه على مصروفات الشركة، ثم يُسوَّى
بإيصالات موثقة، وما يتبقى نقدًا يُردّ للخزينة.

الفرق عن سلفة الموظفين (1150 / HR loans): السلفة تُخصم من المرتب،
أما العهدة فتُسوَّى بمصروفات موثقة؛ وإن زادت المصروفات الموثقة عن العهدة
فالفرق مستحق للموظف (حساب 2200)، لا خصم من مرتبه.
"""

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q, Sum

MONEY = {"max_digits": 15, "decimal_places": 2}


class Custody(models.Model):
    """عهدة موظف — مبلغ مصروف من الخزينة بانتظار التسوية."""

    class Status(models.TextChoices):
        OPEN = "OPEN", "مفتوحة"
        PARTIALLY_SETTLED = "PARTIALLY_SETTLED", "مسددة جزئيًا"
        CLOSED = "CLOSED", "مغلقة"
        REVERSED = "REVERSED", "معكوسة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="custodies",
    )
    employee = models.ForeignKey(
        "hr.Employee",
        on_delete=models.PROTECT,
        verbose_name="الموظف",
        related_name="custodies",
    )
    amount = models.DecimalField("مبلغ العهدة", **MONEY)
    purpose = models.CharField("الغرض", max_length=500)
    issue_date = models.DateField("تاريخ الصرف")
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="custodies",
    )
    # حساب الدليل الذي يُرحَّل عليه هذا الطرف (الأصل/الخصم). فارغ =
    # جذر الشجرة (1160) كما كان قبل وجود الحقل، فلا يتغير أي سجل قديم.
    ledger_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الدليل",
        related_name="custody_ledger_accounts",
    )
    status = models.CharField("الحالة", max_length=20, choices=Status.choices, default=Status.OPEN)
    issue_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة الصرف",
        related_name="custody_issue",
    )
    issue_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد الصرف",
        related_name="custody_issues",
    )
    # عكس الصرف لا يحذف السجل: يبقى REVERSED مربوطًا بحركة/قيد العكس.
    reversal_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة عكس الصرف",
        related_name="custody_issue_reversal",
    )
    reversal_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد عكس الصرف",
        related_name="custody_issue_reversals",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "عهدة"
        verbose_name_plural = "العهد"
        ordering = ["-issue_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_custody_amount_positive"),
            # عهدة مفتوحة واحدة لكل موظف في الشركة — حماية قاعدة بيانات
            # ضد صرفين متزامنين يجتازان فحص الخدمة معًا.
            models.UniqueConstraint(
                fields=["company", "employee"],
                condition=Q(status__in=["OPEN", "PARTIALLY_SETTLED"]),
                name="uq_custody_one_open_per_employee",
            ),
        ]

    def __str__(self):
        return f"عهدة {self.employee.full_name_ar} — {self.amount} ({self.get_status_display()})"

    def clean(self):
        """تطابق شركة العهدة مع شركة الموظف وحساب الخزينة.

        الخدمة تفحص ذلك عند الصرف، لكن أي مسار آخر (admin/import/سكربت)
        كان يمرّ بعهدة على موظف أو خزينة من شركة أخرى.
        """
        from django.core.exceptions import ValidationError as DjangoValidationError

        errors = {}
        if self.employee_id and self.company_id and self.employee.company_id != self.company_id:
            errors["employee"] = "الموظف من شركة أخرى."
        if self.treasury_account_id and self.company_id and self.treasury_account.company_id != self.company_id:
            errors["treasury_account"] = "حساب الخزينة من شركة أخرى."
        if errors:
            raise DjangoValidationError(errors)

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)

    @property
    def covered_amount(self) -> Decimal:
        """ما غطّته التسويات المرحّلة من العهدة (مصروفات مغطاة + مرتجع نقدي)."""
        # تجميعة واحدة لا ثلاث: كل استدعاء كان يضرب استعلامًا مستقلًا،
        # ولوحة الاستحقاقات تقرأ المتبقي لكل عهدة مع كل فتح للرئيسية.
        totals = self.settlements.filter(status=CustodySettlement.Status.POSTED).aggregate(
            covered=Sum("covered_expense"),
            returned=Sum("returned_amount"),
            shortage=Sum("shortage_amount"),
        )
        return (
            (totals["covered"] or Decimal("0"))
            + (totals["returned"] or Decimal("0"))
            + (totals["shortage"] or Decimal("0"))
        )

    @property
    def remaining_balance(self) -> Decimal:
        """المتبقي من العهدة بلا تسوية (المعكوسة رُدّ مبلغها كاملًا)."""
        if self.status == self.Status.REVERSED:
            return Decimal("0")
        return self.amount - self.covered_amount

    @property
    def payable_to_employee(self) -> Decimal:
        """ما استحق للموظف من مصروفات موثقة زادت عن العهدة (حساب 2200)."""
        return self.settlements.filter(status=CustodySettlement.Status.POSTED).aggregate(total=Sum("payable_amount"))[
            "total"
        ] or Decimal("0")


class CustodySettlement(models.Model):
    """تسوية عهدة — سطور مصروفات موثقة + مرتجع نقدي (اختياري)."""

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّلة"
        REVERSED = "REVERSED", "معكوسة"

    custody = models.ForeignKey(
        Custody,
        on_delete=models.PROTECT,
        verbose_name="العهدة",
        related_name="settlements",
    )
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="custody_settlements",
    )
    settlement_date = models.DateField("تاريخ التسوية")
    # الجزء من المصروفات الذي غطّته العهدة (والباقي مستحق للموظف).
    covered_expense = models.DecimalField("المصروفات المغطاة من العهدة", **MONEY, default=Decimal("0"))
    # المستحق للموظف (مصروفات موثقة زادت عن المتبقي) — حساب 2200.
    payable_amount = models.DecimalField("المستحق للموظف", **MONEY, default=Decimal("0"))
    returned_amount = models.DecimalField("المرتجع النقدي", **MONEY, default=Decimal("0"))
    # العجز: جزء من العهدة لم يُغطَّ بمصروف موثّق ولم يُردّ نقدًا. يُحمَّل
    # على الموظف ذمةً مدينة على حساب عجز العهدة (1155، فتُخصم من مرتبه أو تُحصَّل)
    # بسبب مكتوب — بدونه تبقى العهدة معلّقة إلى الأبد وتمنع صرف عهدة جديدة.
    shortage_amount = models.DecimalField("العجز المحمّل على الموظف", **MONEY, default=Decimal("0"))
    shortage_reason = models.CharField("سبب العجز", max_length=255, blank=True, default="")
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الخزينة (للمرتجع)",
        related_name="custody_settlements",
    )
    expense_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد المصروفات",
        related_name="custody_settlement_expenses",
    )
    return_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة المرتجع",
        related_name="custody_settlement_return",
    )
    reversal_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة عكس المرتجع",
        related_name="custody_settlement_reversal",
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.POSTED)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "تسوية عهدة"
        verbose_name_plural = "تسويات العهد"
        ordering = ["-settlement_date", "-id"]

    def __str__(self):
        return f"تسوية عهدة {self.custody_id} — {self.settlement_date}"

    @property
    def total_expenses(self) -> Decimal:
        return self.lines.aggregate(total=Sum("amount"))["total"] or Decimal("0")


class CustodySettlementLine(models.Model):
    """سطر مصروف موثق في تسوية عهدة (حساب مصروف + مبلغ + مرجع الإيصال)."""

    settlement = models.ForeignKey(
        CustodySettlement,
        on_delete=models.CASCADE,
        verbose_name="التسوية",
        related_name="lines",
    )
    expense_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب المصروف",
        related_name="custody_settlement_lines",
    )
    amount = models.DecimalField("المبلغ", **MONEY)
    # بُعد تحليلي اختياري (16 ديسمبر): يُمرَّر لسطر المصروف في post_journal،
    # فيظهر في تقرير المصروفات التحليلية. بلا إجبار.
    cost_center = models.ForeignKey(
        "cost_centers.CostCenter",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مركز التكلفة",
        related_name="custody_settlement_lines",
    )
    receipt_ref = models.CharField("مرجع الإيصال / البيان", max_length=255)

    class Meta:
        verbose_name = "سطر تسوية عهدة"
        verbose_name_plural = "سطور تسويات العهد"
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_custody_settlement_line_positive"),
            # نفس مرجع الإيصال لا يتكرر داخل التسوية الواحدة (حماية قاعدة
            # بيانات؛ الفحص على مستوى الشركة في settle_custody).
            models.UniqueConstraint(fields=["settlement", "receipt_ref"], name="uq_custody_line_receipt_ref"),
        ]

    def __str__(self):
        return f"{self.expense_account.code} — {self.amount} ({self.receipt_ref})"
