from decimal import Decimal
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Sum
from core.models import NumberedDocumentMixin

MONEY = dict(max_digits=18, decimal_places=2)


class Vehicle(models.Model):
    class Status(models.TextChoices):
        AVAILABLE = "AVAILABLE", "متاحة"
        RESERVED = "RESERVED", "محجوزة"
        SOLD = "SOLD", "مباعة"
        CANCELLED = "CANCELLED", "ملغاة"
        # تالفة/مشطوبة: خرجت من المخزون بقيد شطب بخسارة 5200. تختلف عن
        # «ملغاة» (مستند أُلغي بلا أثر مخزون) لأن هذه سيارة موجودة فعلًا
        # تلفت بعد الاستلام.
        DAMAGED = "DAMAGED", "تالفة (مشطوبة)"
        # مرتجعة للمورّد: مرتجع شراء مرحّل أخرجها من المخزون وأعاد سيريالها
        # للمورّد — فلا تُحجز ولا تُباع ولا تدخل تقرير الربحية كقائمة.
        RETURNED = "RETURNED", "مرتجعة للمورّد"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="cartrade_vehicles")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="cartrade_vehicles")
    product = models.ForeignKey("retail.Product", on_delete=models.PROTECT, related_name="cartrade_vehicles")
    chassis_number = models.CharField("رقم الشاسيه/السيريال", max_length=128)
    engine_number = models.CharField(max_length=64, blank=True)
    make = models.CharField(max_length=100)
    model_name = models.CharField(max_length=100, blank=True)
    year = models.PositiveIntegerField(null=True, blank=True)
    color = models.CharField(max_length=50, blank=True)
    odometer_km = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.AVAILABLE)
    purchase_invoice_line = models.ForeignKey(
        "purchasing.PurchaseInvoiceLine",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cartrade_vehicles",
    )
    sale_invoice_line = models.ForeignKey(
        "retail.SalesInvoiceLine", on_delete=models.PROTECT, null=True, blank=True, related_name="cartrade_vehicles"
    )
    sale_price_asked = models.DecimalField(default=Decimal("0"), **MONEY)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cartrade_vehicles_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def purchase_cost(self):
        if not self.purchase_invoice_line_id:
            # سيارة افتتاحية (سيارات ٥): تكلفتها تكلفة وحدة رصيدها الافتتاحي
            # الموثق بشاسيهها، لا صفر يضخّم ربحيتها.
            from retail.models import OpeningStock

            for row in OpeningStock.objects.filter(
                company=self.company, branch=self.branch, product=self.product, status=OpeningStock.Status.POSTED
            ):
                if self.chassis_number in (row.serial_numbers or []):
                    return Decimal(row.unit_cost or 0)
            return Decimal("0")
        line = self.purchase_invoice_line
        return (line.line_total or Decimal("0")) + (line.nonrec_tax_applied_to_stock or Decimal("0"))

    @property
    def landed_cost_total(self):
        if not self.purchase_invoice_line_id:
            return Decimal("0")
        return self.purchase_invoice_line.landed_cost_allocations.filter(document__status="POSTED").aggregate(
            v=Sum("allocated_amount")
        )["v"] or Decimal("0")

    @property
    def total_cost(self):
        return self.purchase_cost + self.landed_cost_total

    def clean(self):
        if self.product_id and self.product.tracking_mode != "SERIAL":
            raise ValidationError({"product": "صنف العربية يجب أن يكون متتبعًا بالسيريال."})
        if self.product_id and self.product.company_id != self.company_id:
            raise ValidationError({"product": "الصنف من شركة أخرى."})
        if self.branch_id and self.branch.company_id != self.company_id:
            raise ValidationError({"branch": "الفرع من شركة أخرى."})

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["company", "chassis_number"], name="cartrade_chassis_company_uniq"),
            models.CheckConstraint(condition=~models.Q(chassis_number=""), name="cartrade_chassis_not_empty"),
            models.CheckConstraint(condition=models.Q(sale_price_asked__gte=0), name="cartrade_asked_gte0"),
        ]
        indexes = [models.Index(fields=["company", "branch", "status"], name="cartrade_ve_company_idx")]

    def __str__(self):
        return f"{self.make} {self.model_name} — {self.chassis_number}"


class VehicleExpense(NumberedDocumentMixin, models.Model):
    class Kind(models.TextChoices):
        LOADING = "LOADING", "تحميل"
        TRANSPORT = "TRANSPORT", "نقل"
        LICENSE = "LICENSE", "ترخيص"
        REPAIR = "REPAIR", "إصلاح"
        BODYWORK = "BODYWORK", "سمكرة ودهان"
        INSURANCE = "INSURANCE", "تأمين"
        OTHER = "OTHER", "أخرى"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="cartrade_expenses")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="cartrade_expenses")
    vehicle = models.ForeignKey(Vehicle, on_delete=models.PROTECT, related_name="expenses")
    number = models.CharField(max_length=32, blank=True)
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.OTHER)
    amount = models.DecimalField(**MONEY)
    expense_date = models.DateField()
    supplier = models.ForeignKey(
        "partners.Supplier", on_delete=models.PROTECT, null=True, blank=True, related_name="cartrade_expenses"
    )
    description = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    landed_cost_document = models.OneToOneField(
        "procurement.LandedCostDocument",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cartrade_expense",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-expense_date", "-id"]
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name="cartrade_expense_gt0")]


class VehicleReservation(NumberedDocumentMixin, models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "فعّال"
        CANCELLED = "CANCELLED", "ملغى"
        CONVERTED = "CONVERTED", "محول لبيع"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="cartrade_reservations")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="cartrade_reservations")
    vehicle = models.ForeignKey(Vehicle, on_delete=models.PROTECT, related_name="reservations")
    customer = models.ForeignKey("partners.Customer", on_delete=models.PROTECT, related_name="cartrade_reservations")
    number = models.CharField(max_length=32, blank=True)
    deposit_amount = models.DecimalField(**MONEY)
    # تاريخ بداية الحجز: الحجز كان له تاريخ انتهاء فقط، فلا يُعرف متى بدأ.
    reserved_from = models.DateField("تاريخ بداية الحجز", null=True, blank=True)
    reserved_until = models.DateField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE)
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount", on_delete=models.PROTECT, related_name="cartrade_reservations"
    )
    # حساب العربون: «إيرادات مقدمة من العملاء» (جذر 2140) أو أي حساب فرعي
    # تحته تختاره الشركة. فارغ = جذر الشجرة. يُحفظ على الحجز فيُرَد ويُطبَّق
    # على نفس الحساب الذي قُبض عليه، حتى لو تغيّر الاختيار بعد ذلك.
    deposit_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب العربون",
        related_name="cartrade_reservation_deposits",
    )
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    treasury_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    reversal_entry = models.ForeignKey(
        "accounting.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    reversal_transaction = models.ForeignKey(
        "treasury.TreasuryTransaction", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    deposit_application_entry = models.ForeignKey(
        "accounting.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    # فاتورة البيع الناتجة عن تحويل الحجز: كانت الحالة وحدها تقول «محوّل لبيع»
    # بلا رابط يُفتح منه المستند.
    sale_invoice = models.ForeignKey(
        "retail.SalesInvoice", on_delete=models.PROTECT, null=True, blank=True, related_name="cartrade_reservations"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-reserved_until", "-id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(deposit_amount__gt=0), name="cartrade_deposit_gt0"),
            models.UniqueConstraint(
                fields=["vehicle"], condition=models.Q(status="ACTIVE"), name="cartrade_one_active_reservation"
            ),
            models.CheckConstraint(
                condition=models.Q(reserved_from__isnull=True)
                | models.Q(reserved_until__gte=models.F("reserved_from")),
                name="cartrade_reservation_dates_order",
            ),
        ]

    def clean(self):
        if self.reserved_from and self.reserved_until and self.reserved_from > self.reserved_until:
            raise ValidationError({"reserved_until": "تاريخ نهاية الحجز يجب أن يكون بعد تاريخ بدايته."})


class VehicleSupplier(models.Model):
    """وسم مورّد الفرد (بائع عربية) — المورّد كيان قائم، والوسم هنا في الموديول.

    مطابقة الفرد بالاسم + التليفون قبل إنشاء سجل جديد، والوسم يفصل موردي
    الأفراد عن الموردين التجاريين في فلتر وتقارير الموديول.
    """

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="cartrade_suppliers")
    supplier = models.OneToOneField("partners.Supplier", on_delete=models.PROTECT, related_name="cartrade_profile")
    is_individual = models.BooleanField(default=True)
    national_id = models.CharField(max_length=64, blank=True)
    auto_created = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        constraints = [models.UniqueConstraint(fields=["company", "supplier"], name="cartrade_supplier_uniq")]

    def __str__(self):
        return f"{self.supplier.name} (فرد)"


class VehicleInstallmentPlan(NumberedDocumentMixin, models.Model):
    """جدول أقساط بيع عربية — استحقاق كل قسط وتحصيله وتأخره.

    بند ٥٣: البيع الآجل للعميل كان يمشي ذمة واحدة بلا جدول، فلا يُعرف قسط
    مستحق ولا متأخر. الفاتورة تبقى كما هي (ذمة 1100 بكامل سعر البيع)، والجدول
    يقسّمها على تواريخ استحقاق: كل قسط يُحصَّل بإيصال عميل مخصَّص على الفاتورة.

    الفائدة (لو وجدت) ليست إيراد بيع: تُقيَّد عند تحصيل القسط مدين 1100 /
    دائن 4230 ثم يُقفلها الإيصال نفسه، فلا يبقى في 1100 رصيد فوائد مؤجلة
    يخالف تقرير الأعمار، ولا يُعجَّل الإيراد قبل استحقاقه.
    """

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "فعّال"
        CLOSED = "CLOSED", "مسدد بالكامل"
        CANCELLED = "CANCELLED", "ملغى"

    class InterestMethod(models.TextChoices):
        NONE = "NONE", "بدون فائدة"
        FLAT = "FLAT", "فائدة ثابتة على أصل التمويل"
        DECLINING = "DECLINING", "فائدة على الرصيد المتناقص"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="cartrade_installment_plans")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="cartrade_installment_plans")
    invoice = models.OneToOneField(
        "retail.SalesInvoice", on_delete=models.PROTECT, related_name="cartrade_installment_plan"
    )
    customer = models.ForeignKey(
        "partners.Customer", on_delete=models.PROTECT, related_name="cartrade_installment_plans"
    )
    vehicle = models.ForeignKey(
        Vehicle, on_delete=models.PROTECT, null=True, blank=True, related_name="installment_plans"
    )
    number = models.CharField(max_length=32, blank=True)
    plan_date = models.DateField("تاريخ الجدول")
    # المقدم المقبوض مع البيع: يُستبعد من أصل التمويل، ويُحصَّل بإيصال مستقل
    # (أو يكون مقبوضًا مع الفاتورة) — فلا يُطالب به العميل مرتين.
    down_payment = models.DecimalField(default=Decimal("0"), **MONEY)
    principal_amount = models.DecimalField("أصل التمويل", **MONEY)
    finance_charge = models.DecimalField("إجمالي الفائدة", default=Decimal("0"), **MONEY)
    interest_rate = models.DecimalField("نسبة الفائدة السنوية %", max_digits=7, decimal_places=4, default=Decimal("0"))
    interest_method = models.CharField(max_length=16, choices=InterestMethod.choices, default=InterestMethod.NONE)
    installments_count = models.PositiveIntegerField("عدد الأقساط")
    frequency_months = models.PositiveSmallIntegerField("كل كم شهر", default=1)
    first_due_date = models.DateField("استحقاق أول قسط")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE)
    # تاريخ الإلغاء: تقرير الأعمار بتاريخ سابق يحتاج أن يعرف متى خرج
    # الجدول من الخدمة، لا حالته اليوم — جدول أُلغي في يناير كان قائمًا
    # في ٣١ ديسمبر. الحقل فارغ للجداول السابقة للإلغاء (ولا مسار إلغاء
    # في الكود بعد: الحالة تُضبط من الإدارة)، فتُعامل كملغاة من البداية.
    cancelled_at = models.DateField("تاريخ الإلغاء", null=True, blank=True)
    # قيد إثبات الفائدة كاملة عند إنشاء الجدول: مدين 1100 / دائن 4230.
    # التحصيل بعدها يقفل الأصل بالتخصيص والفائدة بحركة خزينة على 1100،
    # فلا يبقى أي جزء من الفائدة دفعة مقدمة عند العميل.
    charge_entry = models.ForeignKey(
        "accounting.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-plan_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(down_payment__gte=0), name="cartrade_plan_down_gte0"),
            models.CheckConstraint(condition=models.Q(principal_amount__gt=0), name="cartrade_plan_principal_gt0"),
            models.CheckConstraint(condition=models.Q(finance_charge__gte=0), name="cartrade_plan_charge_gte0"),
            models.CheckConstraint(condition=models.Q(installments_count__gt=0), name="cartrade_plan_count_gt0"),
            models.CheckConstraint(condition=models.Q(frequency_months__gt=0), name="cartrade_plan_freq_gt0"),
        ]
        indexes = [models.Index(fields=["company", "branch", "status"], name="cartrade_plan_company_idx")]

    def __str__(self):
        return f"جدول أقساط {self.display_number}"

    @property
    def total_amount(self):
        return self.principal_amount + self.finance_charge

    @property
    def paid_amount(self):
        return self.installments.aggregate(v=Sum("paid_principal") + Sum("paid_interest"))["v"] or Decimal("0")

    @property
    def remaining_amount(self):
        return self.total_amount - self.paid_amount


class VehicleInstallment(models.Model):
    """قسط واحد في جدول أقساط عربية: أصل + فائدة + تاريخ استحقاق."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "غير مسدد"
        PARTIAL = "PARTIAL", "مسدد جزئيًا"
        PAID = "PAID", "مسدد"

    plan = models.ForeignKey(VehicleInstallmentPlan, on_delete=models.CASCADE, related_name="installments")
    sequence = models.PositiveIntegerField("تسلسل القسط")
    due_date = models.DateField("تاريخ الاستحقاق")
    principal_amount = models.DecimalField("قيمة القسط من الأصل", **MONEY)
    interest_amount = models.DecimalField("فائدة القسط", default=Decimal("0"), **MONEY)
    amount = models.DecimalField("إجمالي القسط", **MONEY)
    paid_principal = models.DecimalField(default=Decimal("0"), **MONEY)
    paid_interest = models.DecimalField(default=Decimal("0"), **MONEY)
    paid_at = models.DateField("تاريخ آخر سداد", null=True, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["plan", "sequence"]
        constraints = [
            models.UniqueConstraint(fields=["plan", "sequence"], name="cartrade_installment_seq_uniq"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="cartrade_installment_amount_gt0"),
            models.CheckConstraint(
                condition=models.Q(paid_principal__gte=0) & models.Q(paid_interest__gte=0),
                name="cartrade_installment_paid_gte0",
            ),
        ]

    def __str__(self):
        return f"قسط {self.sequence}/{self.plan.installments_count}"

    @property
    def paid_amount(self):
        return self.paid_principal + self.paid_interest

    @property
    def remaining_amount(self):
        return self.amount - self.paid_amount

    @property
    def remaining_principal(self):
        return self.principal_amount - self.paid_principal

    @property
    def remaining_interest(self):
        return self.interest_amount - self.paid_interest

    def days_late(self, as_of_date):
        """أيام التأخير: من تاريخ الاستحقاق لتاريخ التقرير، وصفر قبل الاستحقاق."""
        if self.remaining_amount <= 0:
            return 0
        return max(0, (as_of_date - self.due_date).days)


class VehicleInstallmentPayment(models.Model):
    """سداد قسط: الإيصال الذي حصّل النقد وقيد الفائدة الذي عُجل بالإيصال."""

    installment = models.ForeignKey(VehicleInstallment, on_delete=models.CASCADE, related_name="payments")
    receipt = models.ForeignKey(
        "retail.CustomerReceipt", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    # حركة تحصيل فائدة القسط: مدين خزينة / دائن 1100 (الفائدة أُثبتت
    # كاملة عند إنشاء الجدول، فتحصيلها يقفل حساب العميل فقط).
    interest_txn = models.ForeignKey(
        "treasury.TreasuryTransaction", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    treasury_account = models.ForeignKey("treasury.TreasuryAccount", on_delete=models.PROTECT, related_name="+")
    payment_date = models.DateField("تاريخ السداد")
    amount = models.DecimalField(**MONEY)
    principal_amount = models.DecimalField(default=Decimal("0"), **MONEY)
    interest_amount = models.DecimalField(default=Decimal("0"), **MONEY)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-payment_date", "-id"]
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name="cartrade_installment_pay_gt0")]

    def __str__(self):
        return f"سداد قسط {self.installment_id} — {self.amount}"


class EarlySettlementPolicy(models.Model):
    """سياسة تعجيل سداد أقساط العربيات — قرار على مستوى الشركة.

    العميل قد يسدد ما تبقى قبل موعده. الشركة تختار سياستها مرة واحدة:
    بلا أثر، أو غرامة على أصل المتبقي (تعويض عن كسر الجدول)، أو خصم من
    فائدة المتبقي (إسقاط الفائدة غير المكتسبة عن المدة الباقية) — وهو
    العرف في تقسيط السيارات. السياسة تُقرأ عند كل تسوية، وتُحفظ نسختها
    (الوضع والنسبة) على مستند التسوية نفسه فلا يتغيّر رقم قديم بتغيير
    السياسة لاحقًا.
    """

    class Mode(models.TextChoices):
        NONE = "NONE", "بلا غرامة أو خصم"
        PENALTY = "PENALTY", "غرامة تعجيل السداد"
        DISCOUNT = "DISCOUNT", "خصم تعجيل السداد"

    company = models.OneToOneField(
        "core.Company",
        on_delete=models.CASCADE,
        related_name="cartrade_early_settlement_policy",
        verbose_name="الشركة",
    )
    mode = models.CharField("السياسة", max_length=16, choices=Mode.choices, default=Mode.NONE)
    # النسبة على الأساس الذي تفرضه السياسة: الغرامة على أصل المتبقي،
    # والخصم على فائدة المتبقي — لا على إجمالي المتبقي في الحالتين.
    rate = models.DecimalField("النسبة %", max_digits=7, decimal_places=4, default=Decimal("0"))
    # حسابات الأثر: تُربط هنا، وغياب الربط يستعمل الحساب الافتراضي في
    # الدليل (4235 خصم تعجيل سداد / 4240 إيرادات غرامات تعجيل السداد)
    # ويُحفظ الربط، فيبقى قابلًا للتغيير من شاشة الأقساط.
    discount_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="حساب خصم تعجيل السداد",
    )
    penalty_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="حساب إيراد غرامة تعجيل السداد",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "سياسة تعجيل سداد أقساط العربيات"
        verbose_name_plural = "سياسة تعجيل سداد أقساط العربيات"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rate__gte=0) & models.Q(rate__lte=100), name="cartrade_es_rate_range"
            ),
        ]

    def __str__(self):
        return f"تعجيل السداد: {self.get_mode_display()} {self.rate}%"


class VehicleEarlySettlement(NumberedDocumentMixin, models.Model):
    """مستند تعجيل سداد جدول أقساط: تصفية المتبقي مرة واحدة.

    الجدول يبقى كما هو (الفاتورة والأقساط)، والمستند يحفظ صورة الأرقام
    وقت التسوية: المتبقي من الأصل والفائدة، والخصم أو الغرامة، والمبلغ
    المقبوض. الأثر المحاسبي: إيصال على أصل المتبقي، وحركة خزينة على
    الفائدة المكتسبة بعد الخصم، وقيد منفصل بحساب واضح للخصم (مدين
    4235 / دائن 1100) أو للغرامة (مدين 1100 / دائن 4240 ثم تحصيلها).
    """

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّل"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="cartrade_early_settlements")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="cartrade_early_settlements")
    plan = models.OneToOneField(VehicleInstallmentPlan, on_delete=models.PROTECT, related_name="early_settlement")
    number = models.CharField(max_length=32, blank=True)
    settlement_date = models.DateField("تاريخ التسوية")
    mode = models.CharField(max_length=16, choices=EarlySettlementPolicy.Mode.choices)
    rate = models.DecimalField("النسبة المطبقة %", max_digits=7, decimal_places=4, default=Decimal("0"))
    remaining_principal = models.DecimalField("المتبقي من الأصل", **MONEY)
    remaining_interest = models.DecimalField("المتبقي من الفائدة", default=Decimal("0"), **MONEY)
    discount_amount = models.DecimalField("خصم تعجيل السداد", default=Decimal("0"), **MONEY)
    penalty_amount = models.DecimalField("غرامة تعجيل السداد", default=Decimal("0"), **MONEY)
    charged_interest = models.DecimalField("الفائدة المحتسبة", default=Decimal("0"), **MONEY)
    total_paid = models.DecimalField("إجمالي المقبوض", **MONEY)
    treasury_account = models.ForeignKey("treasury.TreasuryAccount", on_delete=models.PROTECT, related_name="+")
    receipt = models.ForeignKey(
        "retail.CustomerReceipt", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    interest_txn = models.ForeignKey(
        "treasury.TreasuryTransaction", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    penalty_txn = models.ForeignKey(
        "treasury.TreasuryTransaction", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    adjustment_entry = models.ForeignKey(
        "accounting.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.POSTED)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-settlement_date", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(discount_amount__gte=0) & models.Q(penalty_amount__gte=0),
                name="cartrade_es_adjustment_gte0",
            ),
            models.CheckConstraint(
                condition=models.Q(remaining_principal__gte=0) & models.Q(remaining_interest__gte=0),
                name="cartrade_es_remaining_gte0",
            ),
            models.UniqueConstraint(fields=["company", "number"], name="cartrade_es_company_number_uniq"),
        ]

    def __str__(self):
        return f"تعجيل سداد {self.display_number} — جدول {self.plan.display_number}"


class VehicleTradeIn(models.Model):
    """مبادلة: استلام عربية العميل القديمة جزءًا من تمن الجديدة (بند ٥٤).

    القديمة تُشترى بفاتورة شراء من العميل نفسه (مورّد فرد) فتدخل المخزون
    بتكلفتها وتُصبح قابلة للبيع، وذمتها (2000) تُقاصّ ذمة فاتورة البيع (1100)
    بقيمة المبادلة. المتبقي في التقييم يُدفع للمرتهن مباشرة (تمويل/رهن) أو
    يُقيَّد على العميل لو التمويل أكبر من قيمة المبادلة (تمويل سالب).
    """

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="cartrade_trade_ins")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="cartrade_trade_ins")
    sale_invoice = models.OneToOneField(
        "retail.SalesInvoice", on_delete=models.PROTECT, related_name="cartrade_trade_in"
    )
    customer = models.ForeignKey("partners.Customer", on_delete=models.PROTECT, related_name="cartrade_trade_ins")
    new_vehicle = models.ForeignKey(
        Vehicle, on_delete=models.PROTECT, null=True, blank=True, related_name="trade_ins_given"
    )
    old_vehicle = models.OneToOneField(Vehicle, on_delete=models.PROTECT, related_name="trade_in")
    appraisal_date = models.DateField("تاريخ التقييم")
    appraised_value = models.DecimalField("قيمة التقييم", **MONEY)
    appraiser = models.CharField("المقيّم", max_length=150, blank=True)
    appraisal_notes = models.TextField("ملاحظات التقييم", blank=True)
    trade_in_value = models.DecimalField("قيمة المبادلة", **MONEY)
    # قبول قيمة أعلى من التقييم قرار مدير لا خطأ إدخال: يُسجَّل صراحةً ويُدقَّق.
    above_appraisal_approved = models.BooleanField("اعتماد قيمة أعلى من التقييم", default=False)
    # مورّد الفاتورة: العميل نفسه موسومًا كمورّد فرد (بائع العربية القديمة).
    supplier = models.ForeignKey("partners.Supplier", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    purchase_invoice = models.ForeignKey(
        "purchasing.PurchaseInvoice", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    settlement_entry = models.ForeignKey(
        "accounting.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    lien_amount = models.DecimalField("تمويل/رهن على القديمة", default=Decimal("0"), **MONEY)
    lien_holder = models.CharField("جهة التمويل/المرتهن", max_length=200, blank=True)
    # حركة سداد المرتهن: حركة خزينة واحدة تقفل ذمة شراء القديمة كاملة
    # وتخصم المطبَّق على فاتورة البيع، وفائض التمويل يُقيَّد على العميل.
    lien_payment = models.ForeignKey(
        "treasury.TreasuryTransaction", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.POSTED)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-appraisal_date", "-id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(appraised_value__gt=0), name="cartrade_tradein_appraisal_gt0"),
            models.CheckConstraint(condition=models.Q(trade_in_value__gt=0), name="cartrade_tradein_value_gt0"),
            models.CheckConstraint(condition=models.Q(lien_amount__gte=0), name="cartrade_tradein_lien_gte0"),
        ]

    def __str__(self):
        return f"مبادلة {self.old_vehicle.chassis_number}"

    @property
    def net_applied(self):
        """الصافي المخصوم من ذمة فاتورة البيع: قيمة المبادلة ناقص ما دُفع للمرتهن."""
        return self.trade_in_value - min(self.lien_amount, self.trade_in_value)

    @property
    def negative_equity(self):
        """تمويل أكبر من قيمة المبادلة — الفرق يُقيَّد على العميل."""
        return max(Decimal("0"), self.lien_amount - self.trade_in_value)

    @property
    def appraisal_variance(self):
        return self.trade_in_value - self.appraised_value
