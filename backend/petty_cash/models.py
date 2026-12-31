"""نماذج صندوق النثريات — صندوق نقدي صغير مستقل بذاته.

الصندوق النثريات شيء ثالث، غير حساب الخزينة النقدي العام (1000) وغير
عهد الموظفين (1160):
- حساب الدليل الخاص به: 1020 «صندوق النثريات» (أصل) — يُنشأ تلقائيًا
  عند أول استخدام (انظر services._petty_cash_account).
- رصيد الصندوق = التمويل الأولي + التسويات (إعادة التعبئة)
  − المصروفات المرحّلة + فروقات الجرد المرحّلة.
  كل حركة تردّ قيدًا مرحّلًا، فيظل رصيد الصندوق المحسوب مساويًا
  لرصيد حساب 1020 في دفتر الأستاذ دائمًا.
- المصروف يُرحَّل فورًا (مدين حساب المصروف / دائن 1020)؛
  التسوية هي إعادة التعبئة فقط (مدين 1020 / دائن الخزينة).
- الصرف الزائد عن رصيد الصندوق مرفوض، والتصحيح بقيد عكسي لا بحذف.
"""

from core.clock import local_date
import datetime
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q, Sum

MONEY = {"max_digits": 15, "decimal_places": 2}

# كود حساب الدليل الخاص بصناديق النثريات.
PETTY_CASH_ACCOUNT_CODE = "1020"


class PettyCashFund(models.Model):
    """صندوق نثريات — مبلغ معتمد وأمين وحساب تمويل."""

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "نشط"
        CLOSED = "CLOSED", "مغلق"
        # صندوق أُنشئ بالخطأ وأُلغي تمويله قبل أي حركة: يبقى في السجل
        # للتدقيق ولا يُحذف، وكل عمليات الصندوق ترفض غير النشط.
        CANCELLED = "CANCELLED", "ملغى"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="petty_cash_funds",
    )
    name = models.CharField("اسم الصندوق", max_length=255)
    code = models.CharField("كود الصندوق", max_length=30)
    custodian = models.ForeignKey(
        "hr.Employee",
        on_delete=models.PROTECT,
        verbose_name="أمين الصندوق",
        related_name="petty_cash_funds",
    )
    # فرع الصندوق يُحفظ عند الإنشاء ولا يُشتقّ من حساب التمويل في
    # كل قراءة: تغيير فرع حساب التمويل لاحقًا كان ينقل تاريخ الصندوق
    # كله إلى فرع آخر. null لصناديق قديمة (تُقرأ من حساب التمويل).
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="petty_cash_funds",
    )
    approved_amount = models.DecimalField("المبلغ المعتمد", **MONEY)
    initial_funding_amount = models.DecimalField("التمويل الأولي", **MONEY)
    funding_treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب التمويل (الخزينة)",
        related_name="petty_cash_funds",
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.ACTIVE)
    # تاريخ الإلغاء: الحالة وحدها «الآن»، فتقرير بتاريخ سابق كان يُسقط صندوقًا
    # أُلغي بعد تاريخه (صندوق أُلغي في نوفمبر يختفي من تقرير سبتمبر). التاريخ
    # يُكتب لحظة الإلغاء، والحالة تبقى للعرض والمنع.
    cancelled_at = models.DateField("تاريخ الإلغاء", null=True, blank=True)
    funding_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة التمويل",
        related_name="petty_cash_funding",
    )
    funding_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد التمويل",
        related_name="petty_cash_fundings",
    )
    # حركة ردّ المتبقي عند الإغلاق. كانت تُرحّل بلا رابط يرجع للصندوق،
    # فتُقرأ "حركة يدوية" ويُعكسها شاشة الخزينة: يرجع 1020 مدينًا والصندوق
    # مغلق ورصيده صفر، فينفصل الحساب عن صندوقه بلا مسار إصلاح.
    closing_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة ردّ المتبقي عند الإغلاق",
        related_name="petty_cash_fund_closing",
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
        verbose_name = "صندوق نثريات"
        verbose_name_plural = "صناديق النثريات"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="uq_petty_cash_fund_code"),
            models.CheckConstraint(condition=Q(approved_amount__gt=0), name="ck_petty_cash_approved_positive"),
            models.CheckConstraint(condition=Q(initial_funding_amount__gt=0), name="ck_petty_cash_funding_positive"),
            models.CheckConstraint(
                condition=Q(initial_funding_amount__lte=models.F("approved_amount")),
                name="ck_petty_cash_funding_within_approved",
            ),
        ]

    def __str__(self):
        return f"صندوق {self.name} — {self.custodian.full_name_ar}"

    @property
    def replenished_total(self) -> Decimal:
        """مجموع إعادة التعبئة المرحّلة (تسويات POSTED).

        قائمة الصناديق تُمرّر التجميع كـannotation (استعلام واحد)
        بدل ثلاث تجميعات لكل صندوق.
        """
        cached = getattr(self, "_replenished_total", None)
        if cached is not None:
            return Decimal(cached)
        return self.settlements.filter(status=PettyCashSettlement.Status.POSTED).aggregate(
            total=Sum("replenishment_amount")
        )["total"] or Decimal("0")

    @property
    def spent_total(self) -> Decimal:
        """مجموع المصروفات المرحّلة."""
        cached = getattr(self, "_spent_total", None)
        if cached is not None:
            return Decimal(cached)
        return self.expenses.filter(status=PettyCashExpense.Status.POSTED).aggregate(total=Sum("amount"))[
            "total"
        ] or Decimal("0")

    @property
    def adjustments_total(self) -> Decimal:
        """مجموع فروقات الجرد والتسليم (موجب = زيادة، سالب = عجز).

        فرق التسليم بين أمينين يُرحَّل ويخصم من رصيد الصندوق كما يخصمه
        الجرد: بلا ضمّه كان الإغلاق يردّ للخزينة رصيدًا أكبر من النقد
        الموجود والعجز يختفي من حساب الصندوق.
        """
        cached = getattr(self, "_adjustments_total", None)
        if cached is not None:
            # قائمة الصناديق: تجميعان من الاستعلام نفسه — فروق الجرد
            # (counts) وفروق التسليم (handovers) — فلا يخالف رصيد القائمة
            # رصيد الكشف التفصيلي (M-082).
            handovers_cached = getattr(self, "_handovers_total", None)
            return Decimal(cached) + Decimal(handovers_cached or 0)
        counts = self.counts.aggregate(total=Sum("difference"))["total"] or Decimal("0")
        handovers = self.handovers.aggregate(total=Sum("difference"))["total"] or Decimal("0")
        return counts + handovers

    @property
    def funded_total(self) -> Decimal:
        return self.initial_funding_amount + self.replenished_total

    @property
    def current_balance(self) -> Decimal:
        """رصيد الصندوق = تمويل − مصروفات + إعادة تعبئة + فروقات جرد.

        الصندوق الملغى رصيده صفر: تمويله عُكس ولم يدخل الخدمة أصلًا. بلا
        هذا كانت الشاشة تعرض صندوقًا ملغى ومعه نقد لم يعد في الخزينة.
        """
        if self.status == PettyCashFund.Status.CANCELLED:
            return Decimal("0")
        return self.funded_total - self.spent_total + self.adjustments_total

    def balance_as_of(self, as_of_date) -> Decimal:
        """رصيد الصندوق كما في تاريخ معيّن — الحركات الفعّالة حتى
        التاريخ فقط: تمويل أولي بتاريخ حركته، تسويات ومصروفات
        مرحّلة وفروقات جرد بتاريخها لا بعده. جرد مؤرخ 10 يناير لا
        يقارن بمصروف 15 يناير فينشأ فرق وهمي."""
        if isinstance(as_of_date, str):
            as_of_date = datetime.date.fromisoformat(as_of_date)
        # الصندوق الملغى لم يدخل الخدمة: رصيده صفر في أي تاريخ، وتمويله
        # ظاهر في السجل كحركة معكوسة لا كرصيد صندوق.
        if self.status == PettyCashFund.Status.CANCELLED:
            return Decimal("0")
        funding_date = None
        if self.funding_transaction_id is not None:
            funding_date = self.funding_transaction.transaction_date
        if funding_date is None:
            funding_date = local_date(self.created_at)
        total = self.initial_funding_amount if funding_date <= as_of_date else Decimal("0")
        # المستند المعكوس يبقى داخلًا حتى تاريخ عكسه: تسوية أو مصروف ديسمبر
        # عُكس في يناير لا يغيّر رصيد ٣١ ديسمبر، وإلا اختلف الرصيد عن دفتر
        # 1020 في ذلك التاريخ. نفس دالتَي الفعّالية المستخدمتين في تقرير
        # أعمار العهد والنثريات، فلا يتفرّق التعريفان.
        from accounting.services import journal_reversal_flips
        from petty_cash.services import expense_active_as_of, settlement_active_as_of

        settlements = list(
            self.settlements.filter(settlement_date__lte=as_of_date).select_related("reversal_transaction")
        )
        expenses = list(self.expenses.filter(expense_date__lte=as_of_date).select_related("journal"))
        flips = journal_reversal_flips(
            [
                expense.journal_id
                for expense in expenses
                if expense.status == PettyCashExpense.Status.REVERSED and expense.journal_id
            ]
        )
        total += sum(
            (row.replenishment_amount for row in settlements if settlement_active_as_of(row, as_of_date)),
            Decimal("0"),
        )
        total -= sum(
            (row.amount for row in expenses if expense_active_as_of(row, as_of_date, flips)),
            Decimal("0"),
        )
        total += self.counts.filter(count_date__lte=as_of_date).aggregate(total=Sum("difference"))["total"] or Decimal(
            "0"
        )
        total += self.handovers.filter(handover_date__lte=as_of_date).aggregate(total=Sum("difference"))[
            "total"
        ] or Decimal("0")
        return total

    @property
    def replenishment_needed(self) -> Decimal:
        """ما يلزم لإعادة الصندوق إلى المبلغ المعتمد."""
        return max(Decimal("0"), self.approved_amount - self.current_balance)


class PettyCashExpense(models.Model):
    """مصروف من صندوق النثريات — يُرحَّل فورًا (مدين المصروف / دائن 1020)."""

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    fund = models.ForeignKey(
        PettyCashFund,
        on_delete=models.PROTECT,
        verbose_name="الصندوق",
        related_name="expenses",
    )
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="petty_cash_expenses",
    )
    expense_date = models.DateField("تاريخ المصروف")
    # بُعد تحليلي اختياري (16 ديسمبر): يُمرَّر لقيد المصروف فيظهر في تقرير
    # المصروفات التحليلية. بلا إجبار: مصروف بلا مركز يترحّل عادي.
    cost_center = models.ForeignKey(
        "cost_centers.CostCenter",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مركز التكلفة",
        related_name="petty_cash_expenses",
    )
    description = models.CharField("البيان", max_length=500)
    expense_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب المصروف",
        related_name="petty_cash_expenses",
    )
    amount = models.DecimalField("المبلغ", **MONEY)
    receipt_ref = models.CharField("مرجع الإيصال / البيان", max_length=255)
    journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="petty_cash_expenses",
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
        verbose_name = "مصروف صندوق نثريات"
        verbose_name_plural = "مصروفات صناديق النثريات"
        ordering = ["-expense_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_petty_cash_expense_positive"),
            # مرجع الإيصال لا يتكرر داخل الصندوق بين المصروفات القائمة،
            # والمعكوس مستثنى: محاسب عكس مصروفًا خطأً يجب أن يقدر
            # يعيد إدخاله بنفس مرجع الإيصال.
            models.UniqueConstraint(
                fields=["fund", "receipt_ref"],
                condition=~Q(status="REVERSED"),
                name="uq_petty_cash_expense_receipt",
            ),
        ]

    def __str__(self):
        return f"مصروف {self.fund.name} — {self.amount} ({self.description})"


class PettyCashSettlement(models.Model):
    """تسوية صندوق نثريات — إعادة تعبئة من الخزينة (مدين 1020 / دائن الخزينة)."""

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّلة"
        REVERSED = "REVERSED", "معكوسة"

    fund = models.ForeignKey(
        PettyCashFund,
        on_delete=models.PROTECT,
        verbose_name="الصندوق",
        related_name="settlements",
    )
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="petty_cash_settlements",
    )
    settlement_date = models.DateField("تاريخ التسوية")
    replenishment_amount = models.DecimalField("مبلغ إعادة التعبئة", **MONEY)
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="petty_cash_settlements",
    )
    transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة إعادة التعبئة",
        related_name="petty_cash_settlement",
    )
    reversal_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة العكس",
        related_name="petty_cash_settlement_reversal",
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
        verbose_name = "تسوية صندوق نثريات"
        verbose_name_plural = "تسويات صناديق النثريات"
        ordering = ["-settlement_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(replenishment_amount__gt=0), name="ck_petty_cash_settlement_positive"),
        ]

    def __str__(self):
        return f"تسوية {self.fund.name} — {self.replenishment_amount}"


class PettyCashCount(models.Model):
    """جرد صندوق نثريات — عدّ فعلي مقابل الرصيد المتوقع، والفرق يُرحَّل.

    عجز (المعدود < المتوقع): مدين 5790 فروقات جرد النقدية / دائن 1020.
    زيادة (المعدود > المتوقع): مدين 1020 / دائن 5790 فروقات جرد النقدية.
    """

    fund = models.ForeignKey(
        PettyCashFund,
        on_delete=models.PROTECT,
        verbose_name="الصندوق",
        related_name="counts",
    )
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="petty_cash_counts",
    )

    class Kind(models.TextChoices):
        COUNT = "count", "جرد"
        # سطر الإغلاق: ردّ المتبقي للخزينة وتصفير رصيد الصندوق. سجل مستقل
        # عن جرد اليوم — جرد ثم إقفال في نفس اليوم هو المسار الطبيعي.
        CLOSING = "closing", "إغلاق"

    kind = models.CharField("النوع", max_length=10, choices=Kind.choices, default=Kind.COUNT)
    count_date = models.DateField("تاريخ الجرد")
    counted_amount = models.DecimalField("المبلغ المعدود", **MONEY)
    expected_amount = models.DecimalField("الرصيد المتوقع", **MONEY)
    difference = models.DecimalField("الفرق (المعدود − المتوقع)", **MONEY, default=Decimal("0"))
    notes = models.TextField("ملاحظات", blank=True)
    adjustment_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد تسوية الفرق",
        related_name="petty_cash_counts",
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
        verbose_name = "جرد صندوق نثريات"
        verbose_name_plural = "جرد صناديق النثريات"
        ordering = ["-count_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(counted_amount__gte=0), name="ck_petty_cash_count_nonnegative"),
            models.UniqueConstraint(fields=["fund", "count_date", "kind"], name="uq_petty_cash_count_fund_date"),
        ]

    def __str__(self):
        return f"جرد {self.fund.name} — {self.count_date} (فرق {self.difference})"


class PettyCashCustodianHandover(models.Model):
    """تسليم أمين صندوق نثريات لآخر — مع عدّ النقد لحظة التسليم."""

    fund = models.ForeignKey(
        PettyCashFund,
        on_delete=models.PROTECT,
        verbose_name="الصندوق",
        related_name="handovers",
    )
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="petty_cash_handovers",
    )
    from_employee = models.ForeignKey(
        "hr.Employee",
        on_delete=models.PROTECT,
        verbose_name="الأمين السابق",
        related_name="petty_cash_handovers_from",
    )
    to_employee = models.ForeignKey(
        "hr.Employee",
        on_delete=models.PROTECT,
        verbose_name="الأمين الجديد",
        related_name="petty_cash_handovers_to",
    )
    handover_date = models.DateField("تاريخ التسليم")
    counted_amount = models.DecimalField("النقد المعدود عند التسليم", **MONEY)
    expected_amount = models.DecimalField("الرصيد المتوقع", **MONEY)
    difference = models.DecimalField("الفرق (المعدود − المتوقع)", **MONEY, default=Decimal("0"))
    # قيد فرق التسليم (عجز/زيادة): بلا ترحيله كان الفرق يُسجَّل على التسليم
    # وحده ويختفي عند إغلاق الصندوق فيُردّ للخزينة أكثر من النقد الموجود.
    adjustment_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد فرق التسليم",
        related_name="petty_cash_handovers",
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "تسليم أمين صندوق نثريات"
        verbose_name_plural = "تسليم أمناء صناديق النثريات"
        ordering = ["-handover_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(counted_amount__gte=0), name="ck_petty_cash_handover_nonnegative"),
        ]

    def __str__(self):
        return f"تسليم {self.fund.name}: {self.from_employee.full_name_ar} ← {self.to_employee.full_name_ar}"
