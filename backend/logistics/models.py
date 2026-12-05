"""نماذج النقل (المرحلة 1: بيانات أساسية — التدفقات الكاملة في المرحلة 2)."""

from decimal import Decimal

from django.db import models

MONEY = {"max_digits": 14, "decimal_places": 2}


class Vehicle(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "نشطة"
        MAINTENANCE = "MAINTENANCE", "في الصيانة"
        INACTIVE = "INACTIVE", "متوقفة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="vehicles",
    )
    plate_number = models.CharField("رقم اللوحة", max_length=32)
    model = models.CharField("الموديل", max_length=128, blank=True)
    driver_name = models.CharField("اسم السائق", max_length=128, blank=True)
    vehicle_type = models.CharField("النوع", max_length=64, blank=True)
    capacity_kg = models.DecimalField("الحمولة (كجم)", max_digits=10, decimal_places=2, default=Decimal("0"))
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.ACTIVE)

    class Meta:
        verbose_name = "مركبة"
        verbose_name_plural = "المركبات"
        unique_together = [("company", "plate_number")]
        ordering = ["plate_number"]

    def __str__(self):
        return self.plate_number


class Driver(models.Model):
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="drivers",
    )
    name = models.CharField("الاسم", max_length=128)
    phone = models.CharField("الهاتف", max_length=32, blank=True)
    license_number = models.CharField("رقم الرخصة", max_length=64, blank=True)
    is_active = models.BooleanField("نشط", default=True)

    class Meta:
        verbose_name = "سائق"
        verbose_name_plural = "السائقون"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Shipment(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "قيد الانتظار"
        IN_TRANSIT = "IN_TRANSIT", "في الطريق"
        DELIVERED = "DELIVERED", "تم التسليم"
        CANCELLED = "CANCELLED", "ملغاة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="shipments",
    )
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="العميل",
        related_name="shipments",
    )
    origin = models.CharField("من", max_length=128)
    destination = models.CharField("إلى", max_length=128)
    weight = models.DecimalField("الوزن (كجم)", max_digits=10, decimal_places=2, default=Decimal("0"))
    price = models.DecimalField("السعر", **MONEY, default=Decimal("0"))
    shipment_date = models.DateField("تاريخ الشحنة", null=True, blank=True)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "شحنة"
        verbose_name_plural = "الشحنات"
        ordering = ["-id"]

    def __str__(self):
        return f"{self.origin} → {self.destination}"


class Trip(models.Model):
    class Status(models.TextChoices):
        PLANNED = "PLANNED", "مخططة"
        IN_PROGRESS = "IN_PROGRESS", "جارية"
        COMPLETED = "COMPLETED", "مكتملة"
        CANCELLED = "CANCELLED", "ملغاة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="trips",
    )
    vehicle = models.ForeignKey(
        Vehicle,
        on_delete=models.PROTECT,
        verbose_name="المركبة",
        related_name="trips",
    )
    driver = models.ForeignKey(
        Driver,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="السائق",
        related_name="trips",
    )
    driver_name = models.CharField("اسم السائق", max_length=128, blank=True)
    origin = models.CharField("من", max_length=128)
    destination = models.CharField("إلى", max_length=128)
    trip_date = models.DateField("تاريخ الرحلة", null=True, blank=True)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.PLANNED)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "رحلة"
        verbose_name_plural = "الرحلات"
        ordering = ["-id"]

    def __str__(self):
        return f"{self.origin} → {self.destination} ({self.vehicle})"
