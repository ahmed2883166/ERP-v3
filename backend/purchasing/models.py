"""نماذج المشتريات: أمر شراء، فاتورة شراء (استلام)، مرتجع مورّد، دفعة مورّد."""
from decimal import Decimal

from django.conf import settings
from django.db import models

MONEY = {"max_digits": 14, "decimal_places": 2}


class PurchaseOrder(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        APPROVED = "APPROVED", "معتمد"
        PARTIAL = "PARTIAL", "استلام جزئي"
        RECEIVED = "RECEIVED", "مستلم بالكامل"
        CANCELLED = "CANCELLED", "ملغي"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="purchase_orders",
    )
    branch = models.ForeignKey(
        "core.Branch", on_delete=models.CASCADE, verbose_name="الفرع",
        related_name="purchase_orders",
    )
    supplier = models.ForeignKey(
        "partners.Supplier", on_delete=models.PROTECT,
        verbose_name="المورّد", related_name="purchase_orders",
    )
    number = models.CharField("رقم الأمر", max_length=32)
    order_date = models.DateField("التاريخ")
    status = models.CharField(
        "الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT,
    )
    subtotal = models.DecimalField("الإجمالي قبل الضريبة", **MONEY, default=Decimal("0"))
    tax_total = models.DecimalField("الضريبة", **MONEY, default=Decimal("0"))
    total = models.DecimalField("الإجمالي", **MONEY, default=Decimal("0"))
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "أمر شراء"
        verbose_name_plural = "أوامر الشراء"
        unique_together = [("company", "number")]
        ordering = ["-order_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.supplier.name}"


class PurchaseOrderLine(models.Model):
    order = models.ForeignKey(
        PurchaseOrder, on_delete=models.CASCADE, verbose_name="الأمر",
        related_name="lines",
    )
    product = models.ForeignKey(
        "retail.Product", on_delete=models.PROTECT, verbose_name="المنتج",
        related_name="purchase_order_lines",
    )
    quantity = models.DecimalField("الكمية المطلوبة", max_digits=14, decimal_places=3)
    received_quantity = models.DecimalField(
        "الكمية المستلمة", max_digits=14, decimal_places=3, default=Decimal("0")
    )
    unit_cost = models.DecimalField("تكلفة الوحدة", **MONEY)
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    line_total = models.DecimalField("إجمالي البند", **MONEY, default=Decimal("0"))

    class Meta:
        verbose_name = "بند أمر شراء"
        verbose_name_plural = "بنود أوامر الشراء"

    def save(self, *args, **kwargs):
        self.line_total = (self.quantity * self.unit_cost).quantize(Decimal("0.01"))
        super().save(*args, **kwargs)


class PurchaseInvoice(models.Model):
    """فاتورة شراء = مستند الاستلام: الترحيل يزيد المخزون ويثبت الذمم الدائنة."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّلة"
        REVERSED = "REVERSED", "معكوسة"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="purchase_invoices",
    )
    branch = models.ForeignKey(
        "core.Branch", on_delete=models.CASCADE, verbose_name="الفرع",
        related_name="purchase_invoices",
    )
    supplier = models.ForeignKey(
        "partners.Supplier", on_delete=models.PROTECT,
        verbose_name="المورّد", related_name="purchase_invoices",
    )
    purchase_order = models.ForeignKey(
        PurchaseOrder, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="أمر الشراء", related_name="invoices",
    )
    number = models.CharField("رقم الفاتورة", max_length=32)
    invoice_date = models.DateField("التاريخ")
    # تاريخ الاستحقاق — من شرط سداد المورّد عند الإنشاء (قابل للتجاوز).
    due_date = models.DateField("تاريخ الاستحقاق", null=True, blank=True)
    status = models.CharField(
        "الحالة", max_length=10, choices=Status.choices, default=Status.DRAFT,
    )
    subtotal = models.DecimalField("الإجمالي قبل الضريبة", **MONEY, default=Decimal("0"))
    tax_total = models.DecimalField("الضريبة", **MONEY, default=Decimal("0"))
    total = models.DecimalField("الإجمالي", **MONEY, default=Decimal("0"))
    # عملة الفاتورة: فارغة = عملة الشركة الأساسية. بنود الفاتورة
    # تُدخل بعملة الفاتورة؛ الإجماليات أعلاه بالعملة الأساسية (ما تراه
    # الدفاتر والتقارير)، وإجماليات *_fc بالعملة الأصلية للعرض.
    currency = models.ForeignKey(
        "core.Currency", on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="العملة", related_name="purchase_invoices",
    )
    exchange_rate = models.DecimalField(
        "سعر الصرف", max_digits=14, decimal_places=6, default=Decimal("1"))
    subtotal_fc = models.DecimalField("الإجمالي قبل الضريبة (عملة أجنبية)", **MONEY, default=Decimal("0"))
    tax_total_fc = models.DecimalField("الضريبة (عملة أجنبية)", **MONEY, default=Decimal("0"))
    total_fc = models.DecimalField("الإجمالي (عملة أجنبية)", **MONEY, default=Decimal("0"))
    # خصم المنبع: نسبة على الصافي قبل الضريبة؛ يخفّض المستحق للمورّد
    # (2000) ويُثبت دائنًا على 2130 «ضريبة خصم منبع مستحقة».
    wht_rate = models.DecimalField(
        "نسبة خصم المنبع %", max_digits=5, decimal_places=2, default=Decimal("0"))
    wht_amount = models.DecimalField("خصم المنبع", **MONEY, default=Decimal("0"))
    wht_amount_fc = models.DecimalField("خصم المنبع (عملة أجنبية)", **MONEY, default=Decimal("0"))
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="القيد", related_name="purchase_invoice",
    )
    # أصل ثابت مرتبط بالفاتورة (اقتناء أصل عبر فاتورة مورّد) — علاقة عادية
    # (FK) لا OneToOne: يجوز لأصل واحد أن ترتبط به عدة فواتير (مثلًا دفعة
    # أولى ثم دفعة أخيرة)، وفاتورة الأصل لا تستلم مخزونًا ولا تُرحّل على 1200.
    asset = models.ForeignKey(
        "assets.Asset", on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="الأصل الثابت", related_name="purchase_invoices",
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "فاتورة شراء"
        verbose_name_plural = "فواتير الشراء"
        unique_together = [("company", "number")]
        ordering = ["-invoice_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.supplier.name}"


class PurchaseInvoiceLine(models.Model):
    invoice = models.ForeignKey(
        PurchaseInvoice, on_delete=models.CASCADE, verbose_name="الفاتورة",
        related_name="lines",
    )
    product = models.ForeignKey(
        "retail.Product", on_delete=models.PROTECT, verbose_name="المنتج",
        related_name="purchase_invoice_lines",
    )
    purchase_order_line = models.ForeignKey(
        PurchaseOrderLine, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="بند أمر الشراء", related_name="invoice_lines",
    )
    quantity = models.DecimalField("الكمية المستلمة", max_digits=14, decimal_places=3)
    unit_cost = models.DecimalField("تكلفة الوحدة", **MONEY)
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    line_total = models.DecimalField("إجمالي البند", **MONEY, default=Decimal("0"))

    class Meta:
        verbose_name = "بند فاتورة شراء"
        verbose_name_plural = "بنود فواتير الشراء"

    def save(self, *args, **kwargs):
        self.line_total = (self.quantity * self.unit_cost).quantize(Decimal("0.01"))
        super().save(*args, **kwargs)


class PurchaseReturn(models.Model):
    """مرتجع مورّد — يخصم المخزون ويخفّض الذمم الدائنة."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="purchase_returns",
    )
    branch = models.ForeignKey(
        "core.Branch", on_delete=models.CASCADE, verbose_name="الفرع",
        related_name="purchase_returns",
    )
    supplier = models.ForeignKey(
        "partners.Supplier", on_delete=models.PROTECT,
        verbose_name="المورّد", related_name="purchase_returns",
    )
    purchase_invoice = models.ForeignKey(
        PurchaseInvoice, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="فاتورة الشراء", related_name="returns",
    )
    number = models.CharField("رقم المرتجع", max_length=32)
    return_date = models.DateField("التاريخ")
    status = models.CharField(
        "الحالة", max_length=10, choices=Status.choices, default=Status.DRAFT,
    )
    subtotal = models.DecimalField("الإجمالي قبل الضريبة", **MONEY, default=Decimal("0"))
    tax_total = models.DecimalField("الضريبة", **MONEY, default=Decimal("0"))
    total = models.DecimalField("الإجمالي", **MONEY, default=Decimal("0"))
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="القيد", related_name="purchase_return",
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مرتجع مورّد"
        verbose_name_plural = "مرتجعات الموردين"
        unique_together = [("company", "number")]
        ordering = ["-return_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.supplier.name}"


class PurchaseReturnLine(models.Model):
    purchase_return = models.ForeignKey(
        PurchaseReturn, on_delete=models.CASCADE, verbose_name="المرتجع",
        related_name="lines",
    )
    product = models.ForeignKey(
        "retail.Product", on_delete=models.PROTECT, verbose_name="المنتج",
        related_name="purchase_return_lines",
    )
    invoice_line = models.ForeignKey(
        PurchaseInvoiceLine, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="بند فاتورة الشراء", related_name="return_lines",
    )
    quantity = models.DecimalField("الكمية", max_digits=14, decimal_places=3)
    unit_cost = models.DecimalField("تكلفة الوحدة (سعر المورّد)", **MONEY)
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    line_total = models.DecimalField("إجمالي البند", **MONEY, default=Decimal("0"))
    # التكلفة الفعلية المخصومة من المخزون (من محرك التكلفة).
    removed_cost = models.DecimalField("التكلفة المخصومة", **MONEY, default=Decimal("0"))

    class Meta:
        verbose_name = "بند مرتجع مورّد"
        verbose_name_plural = "بنود مرتجعات الموردين"

    def save(self, *args, **kwargs):
        self.line_total = (self.quantity * self.unit_cost).quantize(Decimal("0.01"))
        super().save(*args, **kwargs)


class SupplierPayment(models.Model):
    """دفعة لمورّد — صرف خزينة مقابل الذمم الدائنة (حساب 2000)."""

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="supplier_payments",
    )
    branch = models.ForeignKey(
        "core.Branch", on_delete=models.CASCADE, verbose_name="الفرع",
        related_name="supplier_payments",
    )
    supplier = models.ForeignKey(
        "partners.Supplier", on_delete=models.PROTECT,
        verbose_name="المورّد", related_name="payments",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount", on_delete=models.PROTECT,
        verbose_name="حساب الخزينة/البنك", related_name="supplier_payments",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction", on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="حركة الخزينة", related_name="supplier_payment",
    )
    number = models.CharField("رقم الدفعة", max_length=32)
    payment_date = models.DateField("التاريخ")
    amount = models.DecimalField("المبلغ", **MONEY)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "دفعة مورّد"
        verbose_name_plural = "مدفوعات الموردين"
        unique_together = [("company", "number")]
        ordering = ["-payment_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.supplier.name} ({self.amount})"
