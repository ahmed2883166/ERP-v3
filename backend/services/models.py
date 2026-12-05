"""نماذج الخدمات (المرحلة 1: بيانات أساسية — التدفقات الكاملة في المرحلة 2)."""

from decimal import Decimal

from django.db import models

MONEY = {"max_digits": 14, "decimal_places": 2}


class ServiceContract(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        ACTIVE = "ACTIVE", "نشط"
        COMPLETED = "COMPLETED", "مكتمل"
        CANCELLED = "CANCELLED", "ملغي"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="service_contracts",
    )
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="العميل",
        related_name="service_contracts",
    )
    title = models.CharField("عنوان العقد", max_length=200)
    start_date = models.DateField("تاريخ البدء", null=True, blank=True)
    end_date = models.DateField("تاريخ الانتهاء", null=True, blank=True)
    total_amount = models.DecimalField("إجمالي العقد", **MONEY, default=Decimal("0"))
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "عقد خدمة"
        verbose_name_plural = "عقود الخدمة"
        ordering = ["-id"]

    def __str__(self):
        return self.title


class ServiceOrder(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "قيد الانتظار"
        IN_PROGRESS = "IN_PROGRESS", "قيد التنفيذ"
        DONE = "DONE", "منفذ"
        CANCELLED = "CANCELLED", "ملغي"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="service_orders",
    )
    contract = models.ForeignKey(
        ServiceContract,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="العقد",
        related_name="orders",
    )
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="العميل",
        related_name="service_orders",
    )
    title = models.CharField("عنوان الأمر", max_length=200)
    description = models.TextField("الوصف", blank=True)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.PENDING)
    amount = models.DecimalField("المبلغ", **MONEY, default=Decimal("0"))
    order_date = models.DateField("تاريخ الأمر", null=True, blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "أمر شغل"
        verbose_name_plural = "أوامر الشغل"
        ordering = ["-id"]

    def __str__(self):
        return self.title
