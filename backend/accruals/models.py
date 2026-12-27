"""نماذج المصروفات المستحقة والمقدمة — توقيت المصروف المحاسبي.

- المستحق: مصروف استُهلك ولم يُدفع بعد (مدين المصروف / دائن 2120)،
  ثم يُسدَّد من الخزينة (مدين 2120 / دائن الخزينة) على دفعات.
- المقدم: مبلغ دُفع مقدمًا (مدين 1300 / دائن الخزينة)، ثم يُستهلك
  شهريًا بالقسط الثابت (مدين المصروف / دائن 1300).
كل الحركات قيود مرحّلة، والتصحيح بقيد عكسي لا بحذف.
"""

from calendar import monthrange
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP

from django.conf import settings
from django.db import models
from django.db.models import Q, Sum
from core.dates_ar import fmt_date_ar

MONEY = {"max_digits": 15, "decimal_places": 2}
CENT = Decimal("0.01")


def _q(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


class Accrual(models.Model):
    """مصروف مستحق — سُجّل ولم يُسدَّد بعد (حساب 2120)."""

    class Status(models.TextChoices):
        OPEN = "OPEN", "مفتوح"
        PARTIALLY_PAID = "PARTIALLY_PAID", "مسدد جزئيًا"
        PAID = "PAID", "مسدد بالكامل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="accruals",
    )
    description = models.CharField("البيان", max_length=500)
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="accruals",
    )
    # بُعد تحليلي اختياري على سطر المصروف: يُمرَّر إلى post_journal فيظهر
    # في تقرير المصروفات التحليلية. بلا إجبار: استحقاق بلا مركز يترحّل عادي.
    cost_center = models.ForeignKey(
        "cost_centers.CostCenter",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مركز التكلفة",
        related_name="accruals",
    )
    expense_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب المصروف",
        related_name="accruals",
    )
    # حساب الدليل الذي يُرحَّل عليه هذا الطرف (الأصل/الخصم). فارغ =
    # جذر الشجرة (2120) كما كان قبل وجود الحقل، فلا يتغير أي سجل قديم.
    ledger_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الدليل",
        related_name="accrual_ledger_accounts",
    )
    amount = models.DecimalField("مبلغ الاستحقاق", **MONEY)
    due_date = models.DateField("تاريخ الاستحقاق")
    record_date = models.DateField("تاريخ التسجيل")
    # مفتاح عدم التكرار (بند ٢٧ في مسار الاستحقاق): ضغطتان على «تسجيل» أو
    # إعادة إرسال بعد انقطاع كانتا تنشئان استحقاقين وقيدين — مصروفًا
    # والتزامًا مضاعفين في الدفاتر. البصمة تفرّق إعادة الإرسال الحقيقية عن
    # طلب آخر وصل بالمفتاح نفسه (نفس نمط CustomerReceipt في المبيعات).
    idempotency_key = models.CharField("مفتاح عدم التكرار", max_length=64, blank=True, default="")
    idempotency_payload_hash = models.CharField("بصمة حمولة المفتاح", max_length=64, blank=True, default="")
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.OPEN)
    record_journal = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد التسجيل",
        related_name="accrual_records",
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
        verbose_name = "مصروف مستحق"
        verbose_name_plural = "المصروفات المستحقة"
        ordering = ["-record_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_accrual_amount_positive"),
            # المفتاح فريد داخل الشركة؛ الفارغ (طلب قديم أو عميل لا يرسل
            # مفتاحًا) لا يدخل في القيد فلا يمنع أي سجل قائم.
            models.UniqueConstraint(
                fields=["company", "idempotency_key"],
                condition=~Q(idempotency_key=""),
                name="uniq_accrual_idempotency_key",
            ),
        ]

    def __str__(self):
        return f"مستحق {self.description} — {self.amount}"

    @property
    def paid_amount(self) -> Decimal:
        return self.payments.filter(status=AccrualPayment.Status.POSTED).aggregate(total=Sum("amount"))[
            "total"
        ] or Decimal("0")

    @property
    def remaining_balance(self) -> Decimal:
        # المعكوس لا متبقي عليه: قيد العكس ألغى الاستحقاق من الدفاتر،
        # فإرجاع amount - paid_amount كان يعرض المبلغ كاملًا متبقيًا في
        # الشاشة والتقرير. الرقم المشتق يتبع الحالة، ولا يُحذف السجل.
        if self.status == self.Status.REVERSED:
            return Decimal("0.00")
        return self.amount - self.paid_amount


class AccrualPayment(models.Model):
    """دفعة من مصروف مستحق — مدين 2120 / دائن الخزينة."""

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّلة"
        REVERSED = "REVERSED", "معكوسة"

    accrual = models.ForeignKey(
        Accrual,
        on_delete=models.PROTECT,
        verbose_name="الاستحقاق",
        related_name="payments",
    )
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="accrual_payments",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="accrual_payments",
    )
    amount = models.DecimalField("المبلغ", **MONEY)
    payment_date = models.DateField("تاريخ الدفع")
    # مفتاح عدم التكرار للدفعة: ضغطتان على «دفع» كانتا تصرفان المبلغ مرتين
    # من الخزينة وتخفضان الالتزام مرتين.
    idempotency_key = models.CharField("مفتاح عدم التكرار", max_length=64, blank=True, default="")
    idempotency_payload_hash = models.CharField("بصمة حمولة المفتاح", max_length=64, blank=True, default="")
    transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="accrual_payment",
    )
    # الشيك الذي سدّد هذا الاستحقاق: الدفعة تُنشأ من مسار الشيك المؤجل عند
    # الإصدار (مدين 2120 / دائن 1155 بعد زوج الحركة الوسيط)، والارتداد
    # والإلغاء يعكسانها عبر هذا الربط.
    cheque = models.ForeignKey(
        "cheques.Cheque",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الشيك",
        related_name="accrual_payments",
    )
    reversal_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة العكس",
        related_name="accrual_payment_reversal",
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
        verbose_name = "دفعة استحقاق"
        verbose_name_plural = "دفعات الاستحقاقات"
        ordering = ["-payment_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_accrual_payment_positive"),
            models.UniqueConstraint(
                fields=["company", "idempotency_key"],
                condition=~Q(idempotency_key=""),
                name="uniq_accrual_payment_idempotency_key",
            ),
        ]

    def __str__(self):
        return f"دفعة {self.amount} لاستحقاق {self.accrual_id}"


class Prepayment(models.Model):
    """مصروف مقدم — دُفع من الخزينة ويُستهلك شهريًا (حساب 1300)."""

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "نشط"
        COMPLETED = "COMPLETED", "مكتمل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="prepayments",
    )
    description = models.CharField("البيان", max_length=500)
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="prepayments",
    )
    expense_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب المصروف",
        related_name="prepayments",
    )
    # حساب الدليل الذي يُرحَّل عليه هذا الطرف (الأصل/الخصم). فارغ =
    # جذر الشجرة (1300) كما كان قبل وجود الحقل، فلا يتغير أي سجل قديم.
    ledger_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الدليل",
        related_name="prepayment_ledger_accounts",
    )
    # مركز التكلفة (M-007): بُعد تحليلي على سطر المصروف في قيد الاستهلاك
    # وفي شطب الإنهاء المبكر — كان المقدم بلا مركز تكلفة فلا يظهر في تقرير
    # المصروفات التحليلية ولا في تكلفة قسم/عقد. فارغ = بلا مركز.
    cost_center = models.ForeignKey(
        "cost_centers.CostCenter",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مركز التكلفة",
        related_name="prepayments",
    )
    # ضريبة المدخلات المدفوعة مع المقدم (M-007): جزء من المبلغ المدفوع
    # للمورّد ليس مصروفًا مقدمًا بل ضريبة مدخلات تُخصم، فلا تُرسمل على 1300
    # ولا تُستهلك شهريًا. total_amount = الصافي، والمبلغ المدفوع = الصافي +
    # الضريبة. صفر = لا ضريبة (كل السجلات القديمة).
    tax_amount = models.DecimalField("ضريبة المدخلات المدفوعة", **MONEY, default=Decimal("0"))
    tax_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الضريبة",
        related_name="prepayment_tax_accounts",
    )
    # المورّد والعملة: مرجع خارجي على المقدم لمطابقة كشف المورد ومعرفة عملة
    # الالتزام. فارغان للسجلات القديمة (بلا هجرة بيانات)، وعملة فارغة = عملة
    # الشركة. لا تحويل عملات هنا — القيد يُرحَّل بمبلغ المستند كما هو.
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="المورّد",
        related_name="prepayments",
    )
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="العملة",
        related_name="prepayments",
    )
    total_amount = models.DecimalField("إجمالي المبلغ المقدم", **MONEY)
    months = models.PositiveIntegerField("عدد الشهور")
    start_month = models.DateField("شهر البداية (أول يوم في الشهر)")
    # تناسب الشهر الأول بالأيام (اختياري): لو محدد، أول شهر يتحمّل بأيام
    # من هذا التاريخ لآخر الشهر، والباقي يوزَّع على الشهور التالية بنفس
    # الإجمالي. فارغ = السلوك القديم (شهر كامل) فلا يتغير أي سجل قائم.
    proration_start_date = models.DateField(
        "بداية التناسب بالأيام (اختياري)",
        null=True,
        blank=True,
    )
    record_date = models.DateField("تاريخ الدفع")
    # مفتاح من الواجهة يمنع التسجيل المكرر (ضغطتان أو إعادة إرسال): نفس
    # المفتاح يعيد نفس المصروف المقدم بدل صف ثانٍ وحركة خزينة ثانية.
    idempotency_key = models.CharField("مفتاح عدم التكرار", max_length=64, blank=True, default="")
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="prepayments",
    )
    record_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة الدفع",
        related_name="prepayment_record",
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.ACTIVE)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مصروف مقدم"
        verbose_name_plural = "المصروفات المقدمة"
        ordering = ["-record_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(total_amount__gt=0), name="ck_prepayment_total_positive"),
            models.CheckConstraint(condition=Q(months__gte=1), name="ck_prepayment_months_positive"),
            # مفتاح عدم التكرار فريد داخل الشركة؛ المفتاح الفارغ (طلب قديم أو
            # عميل لا يرسل مفتاحًا) لا يدخل في القيد.
            models.UniqueConstraint(
                fields=["company", "idempotency_key"],
                condition=~Q(idempotency_key=""),
                name="uniq_prepayment_idempotency_key",
            ),
        ]

    def __str__(self):
        return f"مقدم {self.description} — {self.total_amount} / {self.months} شهر"

    @property
    def monthly_amount(self) -> Decimal:
        """قسط الشهر المستوي — يبقى بمعناه الحسابي (total ÷ months).

        لا يُخلط بالشهر الأول المتناسب: ``amount_for_index`` تعتمد عليه
        كقسط، فتحويله لرقم متناسب يغيّر حسابًا في مكان آخر بصمت. العرض
        يستخدم ``first_amount``.
        """
        return _q(self.total_amount / Decimal(self.months))

    @property
    def first_amount(self) -> Decimal:
        """مبلغ الشهر الأول فعليًا (المتناسب إن طُلب، وإلا القسط المستوي) — للعرض."""
        first = self.prorated_first_amount
        return first if first is not None else self.monthly_amount

    @property
    def prorated_first_amount(self):
        """قسط الشهر الأول بأيام البداية الفعلية — None إن لم يُطلب التناسب.

        المبلغ = القسط الشهري × (أيام من تاريخ البداية لآخر الشهر ÷ أيام
        الشهر). الباقي يُوزَّع على الشهور التالية، فمجموع الأقساط يظل مساويًا
        للإجمالي تمامًا (حارس الشهر الأخير كما هو).
        """
        start = self.proration_start_date
        if start is None:
            return None
        days_in_month = monthrange(self.start_month.year, self.start_month.month)[1]
        used_days = days_in_month - start.day + 1
        if used_days <= 0:
            return Decimal("0")
        flat = _q(self.total_amount / Decimal(self.months))
        amount = _q(flat * Decimal(used_days) / Decimal(days_in_month))
        return amount if amount <= self.total_amount else self.total_amount

    def amount_for_index(self, index: int) -> Decimal:
        """قسط الشهر رقم index (صفر-based) — الأخير = الباقي بحد أدنى صفر.

        مقدم صغير جدًا (0.06 على 12 شهر) مع تقريب القسط لأعلى يجعل
        مجموع الأشهر السابقة أكبر من الإجمالي، فيخرج قسط الشهر الأخير
        سالبًا ويُرحّل قيدًا عكسيًا بلا أساس — يُقيَّد بصفر.
        """
        if index < 0 or index >= self.months:
            raise ValueError("رقم الشهر خارج مدة المصروف المقدم.")
        prorated = self.prorated_first_amount
        if prorated is not None:
            if index == 0:
                # شهر واحد: لا شيء يُوزَّع بعده — الإجمالي كله في شهره،
                # وإلا بقي الجزء غير المتناسب على 1300 للأبد.
                return self.total_amount if self.months == 1 else prorated
            rest = self.total_amount - prorated
            rest_months = self.months - 1
            if rest_months <= 0:
                return Decimal("0")
            # تقريب لأسفل لكل شهر، والباقي كله للشهر الأخير: يضمن أن
            # مجموع الأقساط = الإجمالي بالقرش (تقريب لأعلى كان يزيد قرشًا).
            per = (rest / Decimal(rest_months)).quantize(CENT, rounding=ROUND_DOWN)
            if index == self.months - 1:
                last = rest - per * (rest_months - 1)
                return last if last > 0 else Decimal("0")
            return per if per <= rest else rest
        monthly = self.monthly_amount
        remaining = self.total_amount - monthly * index
        if index == self.months - 1:
            return remaining if remaining > 0 else Decimal("0")
        if remaining <= 0:
            return Decimal("0")
        # لا يُصرف في شهر أكثر من الباقي فعلًا (تقريب القسط لأعلى
        # في مقدم صغير جدًا كان يجعل المجموع يتجاوز الإجمالي).
        return monthly if monthly <= remaining else remaining

    def month_at_index(self, index: int):
        """تاريخ أول يوم في الشهر رقم index من البداية."""
        year, month = self.start_month.year, self.start_month.month
        month += index
        year += (month - 1) // 12
        month = (month - 1) % 12 + 1
        return self.start_month.replace(year=year, month=month, day=1)

    def index_for_month(self, year: int, month: int):
        """رقم الشهر (صفر-based) لسنة/شهر معينين — None إن كان خارج المدة."""
        start = self.start_month
        idx = (year - start.year) * 12 + (month - start.month)
        if idx < 0 or idx >= self.months:
            return None
        return idx

    @property
    def amortized_amount(self) -> Decimal:
        return self.amortizations.filter(status=Amortization.Status.POSTED).aggregate(total=Sum("amount"))[
            "total"
        ] or Decimal("0")

    @property
    def remaining_balance(self) -> Decimal:
        # المعكوس لا متبقي عليه — نفس قاعدة الاستحقاق: قيد العكس أعاد
        # المبلغ للخزينة، فالمتبقي صفر لا المبلغ كاملًا.
        # والمنتهي مبكرًا كذلك: المتبقي شُطب أو رُدّ، فلا أصل قائم عليه
        # (وإلا ظهر في الأعمار والمطابقة أصلًا وهميًا بعد الإنهاء — M-005).
        if self.status in (self.Status.REVERSED, self.Status.COMPLETED):
            return Decimal("0.00")
        return self.total_amount - self.amortized_amount

    @property
    def months_amortized(self) -> int:
        return self.amortizations.filter(status=Amortization.Status.POSTED).count()

    def schedule(self):
        """جدول الاستهلاك شهرًا بشهر: (السنة، الشهر، المبلغ، مُستهلك؟)."""
        posted = {(a.year, a.month): a for a in self.amortizations.filter(status=Amortization.Status.POSTED)}
        rows = []
        for index in range(self.months):
            first = self.month_at_index(index)
            key = (first.year, first.month)
            rows.append(
                {
                    "year": first.year,
                    "month": first.month,
                    "amount": str(self.amount_for_index(index)),
                    "amortized": key in posted,
                    "journal": posted[key].journal_entry.number if key in posted else None,
                }
            )
        return rows


class Amortization(models.Model):
    """قسط استهلاك شهري لمصروف مقدم — مدين المصروف / دائن 1300."""

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    prepayment = models.ForeignKey(
        Prepayment,
        on_delete=models.PROTECT,
        verbose_name="المصروف المقدم",
        related_name="amortizations",
    )
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="amortizations",
    )
    year = models.PositiveIntegerField("السنة")
    month = models.PositiveIntegerField("الشهر")
    amount = models.DecimalField("مبلغ القسط", **MONEY)
    period_date = models.DateField("تاريخ الفترة (آخر يوم في الشهر)")
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        verbose_name="القيد",
        related_name="amortizations",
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
        verbose_name = "قسط استهلاك مقدم"
        verbose_name_plural = "أقساط استهلاك المقدم"
        ordering = ["prepayment", "year", "month"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_amortization_positive"),
            models.CheckConstraint(condition=Q(month__gte=1) & Q(month__lte=12), name="ck_amortization_month_range"),
            # قسط مرحّل واحد فقط لكل شهر — المعكوس لا يمنع إعادة الاستهلاك.
            models.UniqueConstraint(
                fields=["prepayment", "year", "month"],
                condition=Q(status="POSTED"),
                name="uq_amortization_posted_month",
            ),
        ]

    def __str__(self):
        return f"استهلاك {self.prepayment_id} {self.year}-{self.month:02d}: {self.amount}"


class AccrualInstallment(models.Model):
    """قسط مجدول من مصروف مستحق: تاريخ استحقاق + مبلغ.

    مجموع الأقساط يساوي مبلغ الاستحقاق تمامًا (يُتحقق في الخدمة).
    المدفوع/المتبقي يُشتقان من توزيعات الدفعات المرحّلة
    (AccrualPaymentAllocation) — عكس دفعة يعيد فتح الأقساط تلقائيًا
    بلا تعديل يدوي، ولا شطب صامت لأي مبلغ.
    """

    accrual = models.ForeignKey(
        Accrual,
        on_delete=models.CASCADE,
        verbose_name="الاستحقاق",
        related_name="installments",
    )
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="accrual_installments",
    )
    sequence = models.PositiveIntegerField("الترتيب")
    due_date = models.DateField("تاريخ الاستحقاق")
    amount = models.DecimalField("مبلغ القسط", **MONEY)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "قسط استحقاق"
        verbose_name_plural = "أقساط الاستحقاقات"
        ordering = ["accrual", "due_date", "sequence", "id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_accrual_installment_positive"),
            models.UniqueConstraint(fields=["accrual", "sequence"], name="uq_accrual_installment_sequence"),
        ]

    def __str__(self):
        return f"قسط {self.sequence} لاستحقاق {self.accrual_id}: {self.amount} في {fmt_date_ar(self.due_date)}"

    @property
    def paid_amount(self) -> Decimal:
        total = self.payment_allocations.filter(payment__status=AccrualPayment.Status.POSTED).aggregate(
            total=Sum("amount")
        )["total"] or Decimal("0")
        return total.quantize(CENT, rounding=ROUND_HALF_UP)

    @property
    def remaining_balance(self) -> Decimal:
        # قسط تحت استحقاق معكوس لا متبقي عليه — نفس قاعدة الأب.
        if self.accrual.status == Accrual.Status.REVERSED:
            return Decimal("0.00")
        return self.amount - self.paid_amount

    @property
    def status(self) -> str:
        paid = self.paid_amount
        if paid <= 0:
            return "OPEN"
        if paid >= self.amount:
            return "PAID"
        return "PARTIALLY_PAID"


class AccrualPaymentAllocation(models.Model):
    """توزيع دفعة استحقاق على قسط — الأقدم استحقاقًا أولًا دائمًا."""

    payment = models.ForeignKey(
        AccrualPayment,
        on_delete=models.CASCADE,
        verbose_name="الدفعة",
        related_name="installment_allocations",
    )
    installment = models.ForeignKey(
        AccrualInstallment,
        on_delete=models.CASCADE,
        verbose_name="القسط",
        related_name="payment_allocations",
    )
    amount = models.DecimalField("المبلغ المخصَّص", **MONEY)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "توزيع دفعة على قسط"
        verbose_name_plural = "توزيعات الدفعات على الأقساط"
        ordering = ["payment", "installment__due_date", "id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_accrual_alloc_positive"),
            models.UniqueConstraint(fields=["payment", "installment"], name="uq_accrual_payment_installment"),
        ]

    def __str__(self):
        return f"دفعة {self.payment_id} ← قسط {self.installment_id}: {self.amount}"
