"""نماذج الالتزامات النقدية المجدولة — سجل تواريخ استحقاق ودفعات جزئية.

الالتزام هنا جدول تخطيط نقدي، لا قيد استحقاق جديد: المبلغ مستحق أصلًا
على حساب دائن قائم (ضريبة 2100 / مصروفات مستحقة 2120 / مرتبات 2200 /
موردون 2000...)، والالتزام يحدد متى يُدفع وكم بقي منه. لذلك إنشاء
الالتزام لا يرحّل قيدًا؛ الدفعة وحدها ترحّل (مدين الحساب المستحق /
دائن الخزينة) عبر حركة خزينة.

- العملة: الالتزام بعملته الأصلية + سعر صرف لحظة التسجيل؛ المبلغ
  بالعملة الأساسية = المبلغ × السعر. الدفعة بعملة الالتزام نفسها
  وبسعر صرف لحظة الدفع؛ ما يُرحَّل للخزينة هو المبلغ الأساسي.
- الدفع الجزئي مسموح؛ الدفع الزائد عن المتبقي مرفوض.
- الحالة مشتقة من الدفعات المرحّلة: مفتوح / مسدد جزئيًا / مسدد.
"""

from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.db import models
from django.db.models import Q, Sum

MONEY = {"max_digits": 15, "decimal_places": 2}
CENT = Decimal("0.01")


def _base(amount: Decimal, rate: Decimal) -> Decimal:
    return (Decimal(amount) * Decimal(rate)).quantize(CENT, rounding=ROUND_HALF_UP)


class CashCommitment(models.Model):
    """التزام نقدي مجدول — مبلغ مستحق بتاريخ محدد على حساب دائن."""

    class Type(models.TextChoices):
        TAX = "TAX", "ضرائب"
        RENT = "RENT", "إيجار"
        PAYROLL = "PAYROLL", "مرتبات"
        OTHER = "OTHER", "أخرى"

    class Status(models.TextChoices):
        OPEN = "OPEN", "مفتوح"
        PARTIALLY_PAID = "PARTIALLY_PAID", "مسدد جزئيًا"
        PAID = "PAID", "مسدد"
        # إلغاء الالتزام: التزام لم يعد قائمًا (أُلغي العقد/التوريد) — بدونه
        # يبقى في خطة النقد ومتأخراته للأبد. لا يُلغى ما عليه دفعات مرحّلة.
        CANCELLED = "CANCELLED", "ملغي"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="cash_commitments",
    )
    type = models.CharField("النوع", max_length=16, choices=Type.choices, default=Type.OTHER)
    title = models.CharField("البيان", max_length=500)
    description = models.TextField("تفاصيل", blank=True)
    amount = models.DecimalField("المبلغ (بعملة الالتزام)", **MONEY)
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        verbose_name="العملة",
        related_name="cash_commitments",
    )
    exchange_rate = models.DecimalField(
        "سعر الصرف (أساسي لكل وحدة)", max_digits=18, decimal_places=6, default=Decimal("1")
    )
    due_date = models.DateField("تاريخ الاستحقاق")
    payable_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="الحساب المستحق",
        related_name="cash_commitments",
    )
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.OPEN)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "التزام نقدي مجدول"
        verbose_name_plural = "الالتزامات النقدية المجدولة"
        ordering = ["due_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_cash_commitment_amount_positive"),
            models.CheckConstraint(condition=Q(exchange_rate__gt=0), name="ck_cash_commitment_rate_positive"),
        ]

    def __str__(self):
        return f"{self.get_type_display()} — {self.title} ({self.amount} {self.currency.code})"

    @property
    def amount_base(self) -> Decimal:
        """المبلغ بالعملة الأساسية."""
        return _base(self.amount, self.exchange_rate)

    @property
    def paid_amount(self) -> Decimal:
        """ما دُفع بعملة الالتزام (دفعات مرحّلة فقط)."""
        return self.payments.filter(status=CashCommitmentPayment.Status.POSTED).aggregate(total=Sum("amount"))[
            "total"
        ] or Decimal("0")

    @property
    def paid_base(self) -> Decimal:
        """ما دُفع بالعملة الأساسية."""
        return self.payments.filter(status=CashCommitmentPayment.Status.POSTED).aggregate(total=Sum("amount_base"))[
            "total"
        ] or Decimal("0")

    @property
    def remaining_amount(self) -> Decimal:
        return self.amount - self.paid_amount

    @property
    def remaining_base(self) -> Decimal:
        # القيمة الدفترية للمتبقي بسعر التسجيل — لا قيمة الالتزام
        # ناقص النقد المدفوع بسعر الدفع (فرق العملة ليس سدادًا).
        return _base(self.remaining_amount, self.exchange_rate)

    def refresh_status(self):
        """إعادة حساب الحالة من الدفعات المرحّلة (لا تحفظ).

        الملغي يبقى ملغيًا: الحالة مشتقة من الدفعات، وإعادة حسابها كانت
        تُرجع الالتزام الملغي إلى «مفتوح» في أي تحديث لاحق.
        """
        if self.status == self.Status.CANCELLED:
            return
        paid = self.paid_amount
        if paid <= 0:
            self.status = self.Status.OPEN
        elif paid >= self.amount:
            self.status = self.Status.PAID
        else:
            self.status = self.Status.PARTIALLY_PAID


class CashCommitmentPayment(models.Model):
    """دفعة من التزام نقدي — مدين الحساب المستحق / دائن الخزينة."""

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّلة"
        REVERSED = "REVERSED", "معكوسة"

    commitment = models.ForeignKey(
        CashCommitment,
        on_delete=models.PROTECT,
        verbose_name="الالتزام",
        related_name="payments",
    )
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="cash_commitment_payments",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="cash_commitment_payments",
    )
    amount = models.DecimalField("المبلغ (بعملة الالتزام)", **MONEY)
    exchange_rate = models.DecimalField("سعر الصرف لحظة الدفع", max_digits=18, decimal_places=6, default=Decimal("1"))
    amount_base = models.DecimalField("المبلغ بالعملة الأساسية", **MONEY, default=Decimal("0"))
    payment_date = models.DateField("تاريخ الدفع")
    transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="cash_commitment_payment",
    )
    reversal_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة العكس",
        related_name="cash_commitment_payment_reversal",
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
        verbose_name = "دفعة التزام نقدي"
        verbose_name_plural = "دفعات الالتزامات النقدية"
        ordering = ["-payment_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_cash_commitment_payment_positive"),
            models.CheckConstraint(condition=Q(exchange_rate__gt=0), name="ck_cash_commitment_payment_rate_positive"),
        ]

    def __str__(self):
        return f"دفعة {self.commitment.title} — {self.amount}"

    def save(self, *args, **kwargs):
        if not self.amount_base:
            self.amount_base = _base(self.amount, self.exchange_rate)
        super().save(*args, **kwargs)
