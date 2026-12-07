"""نماذج الخزينة: حسابات النقدية/البنوك وحركات القبض والصرف."""

from decimal import Decimal

from django.conf import settings
from django.db import models


class TreasuryAccount(models.Model):
    """حساب خزينة (صندوق نقدية أو حساب بنكي) مربوط بحساب في الدليل."""

    class Kind(models.TextChoices):
        CASH = "CASH", "نقدية (صندوق)"
        BANK = "BANK", "بنك"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="treasury_accounts",
    )
    name = models.CharField("اسم الحساب", max_length=255)
    kind = models.CharField("النوع", max_length=16, choices=Kind.choices, default=Kind.CASH)
    account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الدليل",
        related_name="treasury_accounts",
    )
    opening_balance = models.DecimalField("الرصيد الافتتاحي", max_digits=15, decimal_places=2, default=Decimal("0"))
    current_balance = models.DecimalField("الرصيد الحالي", max_digits=15, decimal_places=2, default=Decimal("0"))
    # عملة الحساب: فارغة = عملة الشركة الأساسية. الرصيد الحالي
    # بالعملة الأساسية دائمًا؛ العملة للعرض ولإعادة التقييم.
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="العملة",
        related_name="treasury_accounts",
    )
    is_active = models.BooleanField("نشط", default=True)
    # الفرع المالك للحساب — الحسابات القديمة تُرحَّل إلى الفرع الرئيسي
    # (ترحيل بيانات)، والجديدة تتطلب فرعًا (يُملأ من الفرع النشط عند الإنشاء).
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="treasury_accounts",
    )

    class Meta:
        verbose_name = "حساب خزينة"
        verbose_name_plural = "حسابات الخزينة"
        ordering = ["company", "name"]

    def __str__(self):
        return f"{self.name} ({self.get_kind_display()}) — {self.current_balance}"


class TreasuryTransaction(models.Model):
    """حركة قبض أو صرف — ترحّل قيدًا عبر خدمة المحاسبة."""

    class Kind(models.TextChoices):
        RECEIPT = "RECEIPT", "قبض"
        PAYMENT = "PAYMENT", "صرف"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="treasury_transactions",
    )
    treasury_account = models.ForeignKey(
        TreasuryAccount,
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="transactions",
    )
    kind = models.CharField("النوع", max_length=16, choices=Kind.choices)
    amount = models.DecimalField("المبلغ", max_digits=15, decimal_places=2)
    transaction_date = models.DateField("التاريخ")
    description = models.CharField("البيان", max_length=500, blank=True)
    # الحساب المقابل في القيد (إيراد/مصروف/عميل/مورد...)
    counterpart_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="الحساب المقابل",
        related_name="treasury_transactions",
    )
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="treasury_transaction",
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
        verbose_name = "حركة خزينة"
        verbose_name_plural = "حركات الخزينة"
        ordering = ["-transaction_date", "-id"]
        indexes = [models.Index(fields=["company", "treasury_account", "transaction_date"])]

    def __str__(self):
        return f"{self.get_kind_display()} {self.amount} — {self.treasury_account.name}"


class TreasuryTransfer(models.Model):
    """تحويل أموال بين حسابي خزينة — قيد واحد: مدين المستقبِل / دائن المرسِل.

    الرصيدان التشغيليان يتحركان في المعاملة نفسها مع القيد، فلا
    يظهر فرق في مطابقة الخزينة مع الدليل. العكس يردّ الطرفين.
    """

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="treasury_transfers",
    )
    from_account = models.ForeignKey(
        TreasuryAccount,
        on_delete=models.PROTECT,
        verbose_name="من حساب",
        related_name="transfers_out",
    )
    to_account = models.ForeignKey(
        TreasuryAccount,
        on_delete=models.PROTECT,
        verbose_name="إلى حساب",
        related_name="transfers_in",
    )
    amount = models.DecimalField("المبلغ", max_digits=15, decimal_places=2)
    transfer_date = models.DateField("التاريخ")
    description = models.CharField("البيان", max_length=500, blank=True)
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.POSTED)
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="treasury_transfer",
    )
    reversal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد العكس",
        related_name="treasury_transfer_reversal",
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
        verbose_name = "تحويل بين حسابات الخزينة"
        verbose_name_plural = "التحويلات بين حسابات الخزينة"
        ordering = ["-transfer_date", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(from_account=models.F("to_account")),
                name="ck_treasury_transfer_distinct_accounts",
            ),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="ck_treasury_transfer_amount_positive"),
        ]

    def __str__(self):
        return f"تحويل {self.amount} من {self.from_account.name} إلى {self.to_account.name}"
