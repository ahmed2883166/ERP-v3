"""نماذج الشركاء: العملاء والموردون مع الأرصدة الافتتاحية."""
from decimal import Decimal

from django.db import models


class Customer(models.Model):
    """عميل."""

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="customers",
    )
    name = models.CharField("الاسم", max_length=255)
    phone = models.CharField("الهاتف", max_length=32, blank=True)
    email = models.EmailField("البريد الإلكتروني", blank=True)
    address = models.TextField("العنوان", blank=True)
    tax_number = models.CharField("الرقم الضريبي", max_length=64, blank=True)
    credit_limit = models.DecimalField(
        "حد الائتمان", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    opening_balance = models.DecimalField(
        "الرصيد الافتتاحي (مدين)", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    is_active = models.BooleanField("نشط", default=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "عميل"
        verbose_name_plural = "العملاء"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Supplier(models.Model):
    """مورّد."""

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="suppliers",
    )
    name = models.CharField("الاسم", max_length=255)
    phone = models.CharField("الهاتف", max_length=32, blank=True)
    email = models.EmailField("البريد الإلكتروني", blank=True)
    address = models.TextField("العنوان", blank=True)
    tax_number = models.CharField("الرقم الضريبي", max_length=64, blank=True)
    opening_balance = models.DecimalField(
        "الرصيد الافتتاحي (دائن)", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    is_active = models.BooleanField("نشط", default=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مورّد"
        verbose_name_plural = "الموردون"
        ordering = ["name"]

    def __str__(self):
        return self.name
