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
