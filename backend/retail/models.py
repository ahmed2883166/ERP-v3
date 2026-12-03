"""نماذج التجزئة: تصنيف، منتج، مخزون، فاتورة مبيعات وبنودها."""
from decimal import Decimal

from django.conf import settings
from django.db import models

MONEY = {"max_digits": 14, "decimal_places": 2}


class Category(models.Model):
    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="retail_categories",
    )
    name = models.CharField("الاسم", max_length=128)
    parent = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="التصنيف الأب", related_name="children",
    )
    description = models.TextField("الوصف", blank=True)

    class Meta:
        verbose_name = "تصنيف"
        verbose_name_plural = "التصنيفات"
        unique_together = [("company", "name")]
        ordering = ["name"]

    def __str__(self):
        return self.name


class Product(models.Model):
    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="products",
    )
    category = models.ForeignKey(
        Category, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="التصنيف", related_name="products",
    )
    name = models.CharField("الاسم", max_length=200)
    sku = models.CharField("كود الصنف", max_length=64)
    barcode = models.CharField("الباركود", max_length=64, null=True, blank=True, unique=True)
    unit = models.CharField("الوحدة", max_length=32, default="قطعة")
    purchase_price = models.DecimalField("سعر الشراء", **MONEY, default=Decimal("0"))
    sale_price = models.DecimalField("سعر البيع", **MONEY, default=Decimal("0"))
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    is_active = models.BooleanField("نشط", default=True)

    class Meta:
        verbose_name = "منتج"
        verbose_name_plural = "المنتجات"
        unique_together = [("company", "sku")]
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.sku})"


class Stock(models.Model):
    """رصيد منتج في فرع — صف واحد لكل (فرع، منتج)."""

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="stock",
    )
    branch = models.ForeignKey(
        "core.Branch", on_delete=models.CASCADE, verbose_name="الفرع",
        related_name="stock",
    )
    product = models.ForeignKey(
        Product, on_delete=models.CASCADE, verbose_name="المنتج",
        related_name="stock",
    )
    quantity = models.DecimalField("الكمية", max_digits=14, decimal_places=3, default=Decimal("0"))

    class Meta:
        verbose_name = "مخزون"
        verbose_name_plural = "المخزون"
        unique_together = [("branch", "product")]
        ordering = ["product__name"]

    def __str__(self):
        return f"{self.product.name} @ {self.branch.name}: {self.quantity}"


class SalesInvoice(models.Model):
    class PaymentMethod(models.TextChoices):
        CASH = "CASH", "نقدي"
        BANK = "BANK", "بنك"
        CREDIT = "CREDIT", "آجل"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّلة"
        REVERSED = "REVERSED", "معكوسة"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="sales_invoices",
    )
    branch = models.ForeignKey(
        "core.Branch", on_delete=models.CASCADE, verbose_name="الفرع",
        related_name="sales_invoices",
    )
    customer = models.ForeignKey(
        "partners.Customer", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="العميل", related_name="sales_invoices",
    )
    number = models.CharField("رقم الفاتورة", max_length=32)
    invoice_date = models.DateField("التاريخ")
    payment_method = models.CharField(
        "طريقة الدفع", max_length=8, choices=PaymentMethod.choices,
        default=PaymentMethod.CASH,
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="حساب الخزينة/البنك", related_name="sales_invoices",
    )
    status = models.CharField(
        "الحالة", max_length=10, choices=Status.choices, default=Status.DRAFT,
    )
    subtotal = models.DecimalField("الإجمالي قبل الضريبة", **MONEY, default=Decimal("0"))
    tax_total = models.DecimalField("الضريبة", **MONEY, default=Decimal("0"))
    total = models.DecimalField("الإجمالي", **MONEY, default=Decimal("0"))
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="القيد", related_name="sales_invoice",
    )
    reversal_of = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="عكس فاتورة", related_name="reversals",
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "فاتورة مبيعات"
        verbose_name_plural = "فواتير المبيعات"
        unique_together = [("company", "number")]
        ordering = ["-invoice_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.total}"


class SalesInvoiceLine(models.Model):
    invoice = models.ForeignKey(
        SalesInvoice, on_delete=models.CASCADE, verbose_name="الفاتورة",
        related_name="lines",
    )
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, verbose_name="المنتج",
        related_name="invoice_lines",
    )
    quantity = models.DecimalField("الكمية", max_digits=14, decimal_places=3)
    unit_price = models.DecimalField("سعر الوحدة", **MONEY)
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    line_total = models.DecimalField("إجمالي البند", **MONEY, default=Decimal("0"))

    class Meta:
        verbose_name = "بند فاتورة"
        verbose_name_plural = "بنود الفواتير"

    def save(self, *args, **kwargs):
        self.line_total = (self.quantity * self.unit_price).quantize(Decimal("0.01"))
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.product.name} × {self.quantity}"
