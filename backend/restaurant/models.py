"""نماذج المطعم — موديول مثال: صنف قائمة + طلب طاولة (بيانات أساسية فقط)."""

from decimal import Decimal

from django.db import models

MONEY = {"max_digits": 14, "decimal_places": 2}


class MenuItem(models.Model):
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="menu_items",
    )
    name = models.CharField("الاسم", max_length=128)
    category = models.CharField("التصنيف", max_length=64, blank=True)
    price = models.DecimalField("السعر", **MONEY, default=Decimal("0"))
    is_available = models.BooleanField("متاح", default=True)

    class Meta:
        verbose_name = "صنف قائمة"
        verbose_name_plural = "قائمة الطعام"
        ordering = ["category", "name"]

    def __str__(self):
        return self.name


class RestaurantOrder(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "قيد الانتظار"
        PREPARING = "PREPARING", "قيد التحضير"
        SERVED = "SERVED", "تم التقديم"
        PAID = "PAID", "مدفوع"
        CANCELLED = "CANCELLED", "ملغي"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="restaurant_orders",
    )
    table_number = models.CharField("رقم الطاولة", max_length=16)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.PENDING)
    total_amount = models.DecimalField("الإجمالي", **MONEY, default=Decimal("0"))
    notes = models.TextField("ملاحظات", blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "طلب طاولة"
        verbose_name_plural = "طلبات الطاولات"
        ordering = ["-id"]

    def __str__(self):
        return f"طاولة {self.table_number} — {self.get_status_display()}"
