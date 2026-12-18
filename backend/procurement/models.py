"""نماذج المشتريات الداخلية (حزمة النواقص العشرة — البنود 3، 5، 6، 10):


3) طلبات شراء داخلية: PurchaseRequisition + بنودها، وتحويلها إلى
   RFQ أو أمر شراء (عبر خدمات purchasing القائمة).
5) تكاليف إضافية على المشتريات (Landed Cost): LandedCostDocument +
   بنود التكلفة + توزيعها على بنود فاتورة الشراء — التوزيع يرفع
   تكلفة المخزون الفعلية (طبقات FIFO / المتوسط) لا مصروفًا منفصلًا.
6) استرداد نقدي: CustomerRefund (مرتبط بإيصال تحصيل) و SupplierRefund
   (مرتبط بمرتجع مورّد) — مستند مستقل بتدفق نقدي راجع عبر الخزينة.
10) استلام خدمة من المورّد: PurchaseServiceAcceptance + بنودها —
    فاتورة الخدمة لا تُرحَّل قبل استلام معتمد يغطي كمياتها.
"""

from core.models import NumberedDocumentMixin

from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.db import models
from django.db.models import Q

from core.numbering import display_number as _display_number

MONEY = {"max_digits": 14, "decimal_places": 2}


class DocumentCounter(models.Model):
    """عدّاد أرقام داخلي للموديول (بديل عدّادات Company — الموديول
    لا يملك حق تعديل نموذج الشركة)."""

    class Kind(models.TextChoices):
        REQUISITION = "requisition", "طلب شراء داخلي"
        LANDED_COST = "landed_cost", "تكلفة إضافية"
        CUSTOMER_REFUND = "customer_refund", "استرداد عميل"
        SUPPLIER_REFUND = "supplier_refund", "استرداد مورّد"
        SERVICE_ACCEPTANCE = "service_acceptance", "استلام خدمة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="procurement_counters",
    )
    kind = models.CharField("النوع", max_length=24, choices=Kind.choices)
    value = models.PositiveIntegerField("القيمة", default=0)

    class Meta:
        verbose_name = "عدّاد مستندات المشتريات الداخلية"
        verbose_name_plural = "عدّادات مستندات المشتريات الداخلية"
        unique_together = [("company", "kind")]


# ---------------------------------------------------------------------------
# 3) طلبات الشراء الداخلية
# ---------------------------------------------------------------------------


class PurchaseRequisition(NumberedDocumentMixin, models.Model):
    """طلب شراء داخلي: احتياج قسم قبل أمر الشراء أو طلب عروض الأسعار."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        SUBMITTED = "SUBMITTED", "مقدَّم"
        REVIEWED = "REVIEWED", "مراجَع"
        CONVERTED = "CONVERTED", "محوَّل"
        CANCELLED = "CANCELLED", "ملغي"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="purchase_requisitions",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="purchase_requisitions",
    )
    number = models.CharField("رقم الطلب", max_length=32, blank=True, default="")
    requisition_date = models.DateField("التاريخ")
    department = models.CharField("القسم", max_length=120)
    purpose = models.TextField("الغرض من الشراء")
    status = models.CharField(
        "الحالة",
        max_length=12,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        verbose_name="مقدِّم الطلب",
        related_name="requisitions_requested",
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="المراجِع",
        related_name="requisitions_reviewed",
    )
    reviewed_at = models.DateTimeField("تاريخ المراجعة", null=True, blank=True)
    # التحويل: إلى طلب عروض أسعار أو أمر شراء (واحد منهما فقط).
    converted_rfq = models.ForeignKey(
        "purchasing.SupplierRFQ",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="طلب عرض الأسعار المحوَّل إليه",
        related_name="requisitions",
    )
    converted_order = models.ForeignKey(
        "purchasing.PurchaseOrder",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أمر الشراء المحوَّل إليه",
        related_name="requisitions",
    )
    total = models.DecimalField("الإجمالي التقديري", **MONEY, default=Decimal("0"))
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
        related_name="requisitions_created",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    @property
    def display_number(self) -> str:
        """رقم المستند للعرض — «مسودة #<id>» قبل الترقيم."""
        return _display_number(self)

    class Meta:
        verbose_name = "طلب شراء داخلي"
        verbose_name_plural = "طلبات الشراء الداخلية"
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~Q(number=""),
                name="procurement_purchaserequisition_company_number_uniq",
            )
        ]
        ordering = ["-requisition_date", "-id"]

    def __str__(self):
        return f"{self.display_number} — {self.department}"


class PurchaseRequisitionLine(models.Model):
    requisition = models.ForeignKey(
        PurchaseRequisition,
        on_delete=models.CASCADE,
        verbose_name="الطلب",
        related_name="lines",
    )
    product = models.ForeignKey(
        "retail.Product",
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="requisition_lines",
    )
    quantity = models.DecimalField("الكمية المطلوبة", max_digits=14, decimal_places=3)
    estimated_unit_cost = models.DecimalField("التكلفة التقديرية للوحدة", **MONEY)
    line_total = models.DecimalField("إجمالي البند التقديري", **MONEY, default=Decimal("0"))
    notes = models.CharField("ملاحظات", max_length=255, blank=True)

    class Meta:
        verbose_name = "بند طلب شراء داخلي"
        verbose_name_plural = "بنود طلبات الشراء الداخلية"

    def save(self, *args, **kwargs):
        self.line_total = (self.quantity * self.estimated_unit_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# 5) التكاليف الإضافية على المشتريات (Landed Cost)
# ---------------------------------------------------------------------------


class LandedCostDocument(NumberedDocumentMixin, models.Model):
    """مستند تكاليف إضافية على فاتورة شراء مرحّلة (شحن/تخليص/جمارك...).

    التكلفة الإضافية تُحمَّل على تكلفة المخزون الفعلية لبنود الفاتورة
    (لا مصروف منفصل)، وتُقيَّد دائنةً على المورّد (2000) — فهي مستحقة
    الدفع لمن قدّم الخدمة، وتُسدَّد بدفعة مورّد عادية.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    class Basis(models.TextChoices):
        VALUE = "VALUE", "بنسبة قيمة البند"
        QUANTITY = "QUANTITY", "بنسبة كمية البند"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="landed_cost_documents",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="landed_cost_documents",
    )
    purchase_invoice = models.ForeignKey(
        "purchasing.PurchaseInvoice",
        on_delete=models.PROTECT,
        verbose_name="فاتورة الشراء",
        related_name="landed_costs",
    )
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        verbose_name="المستحق له (المورّد/الناقل)",
        related_name="landed_cost_documents",
    )
    number = models.CharField("رقم المستند", max_length=32, blank=True, default="")
    document_date = models.DateField("التاريخ")
    allocation_basis = models.CharField(
        "أساس التوزيع",
        max_length=10,
        choices=Basis.choices,
        default=Basis.VALUE,
    )
    status = models.CharField(
        "الحالة",
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    total_amount = models.DecimalField("إجمالي التكلفة الإضافية", **MONEY, default=Decimal("0"))
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="landed_cost_document",
    )
    posted_at = models.DateTimeField("تاريخ الترحيل", null=True, blank=True)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    @property
    def display_number(self) -> str:
        """رقم المستند للعرض — «مسودة #<id>» قبل الترقيم."""
        return _display_number(self)

    class Meta:
        verbose_name = "مستند تكاليف إضافية"
        verbose_name_plural = "مستندات التكاليف الإضافية"
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~Q(number=""),
                name="procurement_landedcostdocument_company_number_uniq",
            )
        ]
        ordering = ["-document_date", "-id"]

    def __str__(self):
        return f"{self.display_number} — {self.purchase_invoice.number}"


class LandedCostLine(models.Model):
    """بند تكلفة إضافية واحدة (شحن، تخليص، جمارك، غيره)."""

    class Kind(models.TextChoices):
        FREIGHT = "FREIGHT", "شحن/نقل"
        CLEARANCE = "CLEARANCE", "تخليص جمركي"
        CUSTOMS = "CUSTOMS", "جمارك/رسوم"
        OTHER = "OTHER", "أخرى"

    document = models.ForeignKey(
        LandedCostDocument,
        on_delete=models.CASCADE,
        verbose_name="المستند",
        related_name="cost_lines",
    )
    kind = models.CharField("نوع التكلفة", max_length=12, choices=Kind.choices)
    description = models.CharField("البيان", max_length=255, blank=True)
    amount = models.DecimalField("المبلغ", **MONEY)

    class Meta:
        verbose_name = "بند تكلفة إضافية"
        verbose_name_plural = "بنود التكاليف الإضافية"


class LandedCostAllocation(NumberedDocumentMixin, models.Model):
    """توزيع التكلفة الإضافية على بند فاتورة شراء — يُنشأ عند الترحيل.

    يُخزَّن أثر الترحيل على المخزون هنا حتى يُعكَس بدقة:
    - FIFO: تعديلات طبقات الاستلام (layer_adjustments).
    - AVG: المتوسط قبل/بعد.
    - STD: لا أثر على المخزون — التكلفة كلها فرق معياري (5100).
    """

    document = models.ForeignKey(
        LandedCostDocument,
        on_delete=models.CASCADE,
        verbose_name="المستند",
        related_name="allocations",
    )
    invoice_line = models.ForeignKey(
        "purchasing.PurchaseInvoiceLine",
        on_delete=models.PROTECT,
        verbose_name="بند فاتورة الشراء",
        related_name="landed_cost_allocations",
    )
    product = models.ForeignKey(
        "retail.Product",
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="landed_cost_allocations",
    )
    # مخزن الاستلام الذي مُسّت طبقاته/متوسطه فعلًا — العكس والحراسة
    # عليه بعينه، لا أول صف مخزون للمنتج في الفرع. فارغ = صف قديم
    # بلا مخزن (أو توزيع قبل حفظ المخزن فيُشتق من الاستلام).
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="مخزن الاستلام",
        related_name="landed_cost_allocations",
    )
    allocated_amount = models.DecimalField("المبلغ الموزَّع", **MONEY)
    cost_method = models.CharField("طريقة تقييم المنتج عند الترحيل", max_length=8, default="FIFO")
    basis_weight = models.DecimalField(
        "وزن التوزيع (قيمة البند أو كميته)", max_digits=14, decimal_places=2, default=Decimal("0")
    )
    remaining_quantity = models.DecimalField(
        "الكمية المتبقية في المخزون عند الترحيل", max_digits=14, decimal_places=3, default=Decimal("0")
    )
    consumed_quantity = models.DecimalField(
        "الكمية المصروفة قبل الترحيل", max_digits=14, decimal_places=3, default=Decimal("0")
    )
    unit_extra = models.DecimalField(
        "التكلفة الإضافية لوحدة البند", max_digits=14, decimal_places=4, default=Decimal("0")
    )
    old_unit_cost = models.DecimalField(
        "تكلفة الوحدة قبل الترحيل (طبقة FIFO / متوسط AVG)", max_digits=14, decimal_places=4, default=Decimal("0")
    )
    new_unit_cost = models.DecimalField(
        "تكلفة الوحدة بعد الترحيل", max_digits=14, decimal_places=4, default=Decimal("0")
    )
    # تشغيلة الاستلام ومقدار رفع تكلفة وحدتها فعليًا (موزونًا إن
    # ضمّت التشغيلة كميات من استلامات أخرى) — حتى يُقيَّم عجز جردها
    # بالتكلفة بعد التكلفة الإضافية ويُعكَس المقدار نفسه.
    batch_number = models.CharField("رقم التشغيلة", max_length=64, blank=True)
    batch_unit_delta = models.DecimalField(
        "رفع تكلفة وحدة التشغيلة", max_digits=14, decimal_places=4, default=Decimal("0")
    )
    # تعديلات طبقات FIFO: [{layer_id, old_unit_cost, new_unit_cost, quantity}]
    layer_adjustments = models.JSONField("تعديلات الطبقات", default=list, blank=True)

    class Meta:
        verbose_name = "توزيع تكلفة إضافية"
        verbose_name_plural = "توزيعات التكاليف الإضافية"
        unique_together = [("document", "invoice_line")]


# ---------------------------------------------------------------------------
# 6) الاسترداد النقدي
# ---------------------------------------------------------------------------


class CustomerRefund(NumberedDocumentMixin, models.Model):
    """استرداد نقدي لعميل — مرتبط بإيصال تحصيل سابق.

    مستند مستقل بتدفق نقدي راجع (صرف خزينة)، لا إيصال سالب ولا قيد
    يدوي. قيده: مدين العملاء (1100) / دائن حساب الخزينة — عبر حركة
    خزينة (post_treasury_transaction) فيُسجَّل الصرف في الخزينة أيضًا.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="customer_refunds",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="customer_refunds",
    )
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.PROTECT,
        verbose_name="العميل",
        related_name="refunds",
    )
    receipt = models.ForeignKey(
        "retail.CustomerReceipt",
        on_delete=models.PROTECT,
        verbose_name="إيصال التحصيل",
        related_name="refunds",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة/البنك",
        related_name="customer_refunds",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="customer_refund",
    )
    number = models.CharField("رقم الاسترداد", max_length=32, blank=True, default="")
    refund_date = models.DateField("التاريخ")
    amount = models.DecimalField("المبلغ", **MONEY)
    status = models.CharField(
        "الحالة",
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    @property
    def display_number(self) -> str:
        """رقم المستند للعرض — «مسودة #<id>» قبل الترقيم."""
        return _display_number(self)

    class Meta:
        verbose_name = "استرداد نقدي لعميل"
        verbose_name_plural = "استردادات نقدية للعملاء"
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~Q(number=""),
                name="procurement_customerrefund_company_number_uniq",
            )
        ]
        ordering = ["-refund_date", "-id"]

    def __str__(self):
        return f"{self.display_number} — {self.customer.name} ({self.amount})"


class SupplierRefund(NumberedDocumentMixin, models.Model):
    """استرداد نقدي من مورّد — مرتبط بمرتجع مورّد مرحّل.

    المرتجع وحده يخفّض المستحق للمورّد؛ وهذا المستند هو التدفق النقدي
    الراجع فعلًا (قبض خزينة). قيده: مدين حساب الخزينة / دائن الموردين
    (2000) — عبر حركة خزينة.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    class Method(models.TextChoices):
        CASH = "CASH", "نقدي"
        BANK = "BANK", "بنك"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="supplier_refunds",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="supplier_refunds",
    )
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        verbose_name="المورّد",
        related_name="refunds",
    )
    purchase_return = models.ForeignKey(
        "purchasing.PurchaseReturn",
        on_delete=models.PROTECT,
        verbose_name="مرتجع المورّد",
        related_name="refunds",
    )
    method = models.CharField(
        "طريقة الاسترداد",
        max_length=8,
        choices=Method.choices,
        default=Method.CASH,
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة/البنك",
        related_name="supplier_refunds",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="supplier_refund",
    )
    number = models.CharField("رقم الاسترداد", max_length=32, blank=True, default="")
    refund_date = models.DateField("التاريخ")
    amount = models.DecimalField("المبلغ", **MONEY)
    status = models.CharField(
        "الحالة",
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    @property
    def display_number(self) -> str:
        """رقم المستند للعرض — «مسودة #<id>» قبل الترقيم."""
        return _display_number(self)

    class Meta:
        verbose_name = "استرداد نقدي من مورّد"
        verbose_name_plural = "استردادات نقدية من الموردين"
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~Q(number=""),
                name="procurement_supplierrefund_company_number_uniq",
            )
        ]
        ordering = ["-refund_date", "-id"]

    def __str__(self):
        return f"{self.display_number} — {self.supplier.name} ({self.amount})"


# ---------------------------------------------------------------------------
# 10) استلام خدمة من المورّد
# ---------------------------------------------------------------------------


class PurchaseServiceAcceptance(NumberedDocumentMixin, models.Model):
    """استلام خدمة من مورّد (صيانة/استشارة/نقل...): تأكيد أن الخدمة
    قُدِّمت فعلًا قبل ترحيل فاتورتها.

    البوابة: إن وُجد استلام واحد على الأقل لأمر الشراء (بأي حالة عدا
    الملغي) فلا تُرحَّل أي فاتورة شراء عليه إلا باستلام معتمد يغطي
    كميات بنودها — انظر procurement.services.require_service_acceptance
    والبوابة في purchasing.services.post_purchase_invoice. أمر بلا
    أي استلام يُعامَل كأمر بضاعة عادي ويُرحَّل من غير بوابة.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        ACCEPTED = "ACCEPTED", "مستلَمة"
        CANCELLED = "CANCELLED", "ملغاة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="service_acceptances",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="service_acceptances",
    )
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        verbose_name="المورّد",
        related_name="service_acceptances",
    )
    purchase_order = models.ForeignKey(
        "purchasing.PurchaseOrder",
        on_delete=models.PROTECT,
        verbose_name="أمر الشراء",
        related_name="service_acceptances",
    )
    number = models.CharField("رقم الاستلام", max_length=32, blank=True, default="")
    acceptance_date = models.DateField("التاريخ")
    status = models.CharField(
        "الحالة",
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="المستلِم",
        related_name="service_acceptances_received",
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
        related_name="service_acceptances_created",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    @property
    def display_number(self) -> str:
        """رقم المستند للعرض — «مسودة #<id>» قبل الترقيم."""
        return _display_number(self)

    class Meta:
        verbose_name = "استلام خدمة من مورّد"
        verbose_name_plural = "استلامات الخدمات من الموردين"
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~Q(number=""),
                name="procurement_purchaseserviceacceptance_company_number_uniq",
            )
        ]
        ordering = ["-acceptance_date", "-id"]

    def __str__(self):
        return f"{self.display_number} — {self.purchase_order.number}"


class PurchaseServiceAcceptanceLine(models.Model):
    acceptance = models.ForeignKey(
        PurchaseServiceAcceptance,
        on_delete=models.CASCADE,
        verbose_name="الاستلام",
        related_name="lines",
    )
    purchase_order_line = models.ForeignKey(
        "purchasing.PurchaseOrderLine",
        on_delete=models.PROTECT,
        verbose_name="بند أمر الشراء",
        related_name="service_acceptance_lines",
    )
    quantity_accepted = models.DecimalField("الكمية المستلَمة", max_digits=14, decimal_places=3)
    notes = models.CharField("ملاحظات", max_length=255, blank=True)

    class Meta:
        verbose_name = "بند استلام خدمة"
        verbose_name_plural = "بنود استلامات الخدمات"


class StockLotEvidence(models.Model):
    """دليل كمية شريحة استلام — سجل إضافي، لا يغيّر تقييم المخزون.

    كل حركة مخزون لصنف متوسط مرجح تُترجم إلى حدث هنا: استلام يفتح أصلًا
    كميًا، بيع يُنسب إليه إن كان الأصل الوحيد المثبت في مخزنه، وأي حركة
    أخرى (تحويل/مرتجع/تسوية/افتتاحي/صرف داخلي) تعلن أن الكمية في ذلك
    المخزن لم تعد تُنسب إلى أصل بعينه. الكمية غير المثبتة تبقى مرئية
    كحالة، لا تُقدَّر ولا تُوزَّع.
    """

    class Kind(models.TextChoices):
        RECEIPT = "RECEIPT", "فتح أصل استلام"
        SALE = "SALE", "خروج بيع منسوب"
        UNPROVEN = "UNPROVEN", "حركة أفقدت الإثبات"
        AMBIGUOUS_SALE = "AMBIGUOUS_SALE", "بيع بلا أصل مثبت"

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="stock_lot_evidence")
    branch = models.ForeignKey("core.Branch", on_delete=models.CASCADE, related_name="stock_lot_evidence")
    warehouse = models.ForeignKey(
        "warehouses.Warehouse", on_delete=models.SET_NULL, null=True, blank=True, related_name="stock_lot_evidence"
    )
    product = models.ForeignKey("retail.Product", on_delete=models.CASCADE, related_name="stock_lot_evidence")
    movement = models.ForeignKey("retail.StockMovement", on_delete=models.CASCADE, related_name="lot_evidence")
    kind = models.CharField("نوع الحدث", max_length=20, choices=Kind.choices)
    # هوية أصل الاستلام: "<source_type>:<source_id>" لحركة الاستلام التي فتحته.
    origin_key = models.CharField("أصل الاستلام", max_length=160, blank=True, default="")
    quantity = models.DecimalField("الكمية", max_digits=14, decimal_places=3, default=Decimal("0"))
    reason = models.CharField("سبب فقد الإثبات", max_length=255, blank=True, default="")
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "دليل شريحة استلام"
        verbose_name_plural = "أدلة شرائح الاستلام"
        ordering = ["id"]
        indexes = [
            models.Index(
                fields=["company", "branch", "product", "warehouse", "kind"],
                name="proc_lotevidence_lookup_idx",
            )
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["movement", "origin_key"], name="procurement_stocklotevidence_movement_origin_uniq"
            )
        ]
