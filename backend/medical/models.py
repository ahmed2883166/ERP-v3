"""نماذج القطاع الطبي (المرحلة 1: بيانات أساسية — التدفقات الكاملة في المرحلة 2)."""
from decimal import Decimal

from django.db import models

MONEY = {"max_digits": 14, "decimal_places": 2}


class Patient(models.Model):
    class Gender(models.TextChoices):
        MALE = "MALE", "ذكر"
        FEMALE = "FEMALE", "أنثى"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="patients",
    )
    name = models.CharField("الاسم", max_length=128)
    phone = models.CharField("الهاتف", max_length=32, blank=True)
    age = models.PositiveIntegerField("العمر", null=True, blank=True)
    gender = models.CharField(
        "النوع", max_length=6, choices=Gender.choices, default=Gender.MALE
    )
    address = models.CharField("العنوان", max_length=255, blank=True)
    date_of_birth = models.DateField("تاريخ الميلاد", null=True, blank=True)
    national_id = models.CharField("الرقم القومي", max_length=32, blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مريض"
        verbose_name_plural = "المرضى"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Appointment(models.Model):
    class Status(models.TextChoices):
        SCHEDULED = "SCHEDULED", "محجوز"
        COMPLETED = "COMPLETED", "تم"
        CANCELLED = "CANCELLED", "ملغي"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="appointments",
    )
    patient = models.ForeignKey(
        Patient, on_delete=models.CASCADE, verbose_name="المريض",
        related_name="appointments",
    )
    appointment_date = models.DateTimeField("تاريخ الموعد")
    doctor_name = models.CharField("اسم الطبيب", max_length=128, blank=True)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.SCHEDULED)
    notes = models.TextField("ملاحظات", blank=True)

    class Meta:
        verbose_name = "موعد"
        verbose_name_plural = "المواعيد"
        ordering = ["appointment_date"]

    def __str__(self):
        return f"{self.patient} — {self.appointment_date}"


class Visit(models.Model):
    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="visits",
    )
    patient = models.ForeignKey(
        Patient, on_delete=models.CASCADE, verbose_name="المريض",
        related_name="visits",
    )
    appointment = models.ForeignKey(
        Appointment, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="الموعد", related_name="visits",
    )
    visit_date = models.DateField("تاريخ الزيارة")
    doctor_name = models.CharField("اسم الطبيب", max_length=128, blank=True)
    diagnosis = models.TextField("التشخيص", blank=True)
    total_amount = models.DecimalField("الإجمالي", **MONEY, default=Decimal("0"))
    notes = models.TextField("ملاحظات", blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "زيارة"
        verbose_name_plural = "الزيارات"
        ordering = ["-visit_date"]

    def __str__(self):
        return f"{self.patient} — {self.visit_date}"
