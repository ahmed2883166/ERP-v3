"""نماذج المقاولات (المرحلة 1: بيانات أساسية — التدفقات الكاملة في المرحلة 2)."""
from decimal import Decimal

from django.db import models


class Project(models.Model):
    """مشروع مقاولات."""

    class Status(models.TextChoices):
        PLANNING = "PLANNING", "تخطيط"
        ACTIVE = "ACTIVE", "جاري"
        ON_HOLD = "ON_HOLD", "متوقف مؤقتًا"
        COMPLETED = "COMPLETED", "مكتمل"
        CANCELLED = "CANCELLED", "ملغى"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="projects",
    )
    name = models.CharField("اسم المشروع", max_length=255)
    client = models.ForeignKey(
        "partners.Customer", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="العميل", related_name="projects",
    )
    location = models.CharField("الموقع", max_length=255, blank=True)
    start_date = models.DateField("تاريخ البداية", null=True, blank=True)
    end_date = models.DateField("تاريخ النهاية", null=True, blank=True)
    budget = models.DecimalField(
        "الميزانية", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    status = models.CharField(
        "الحالة", max_length=16, choices=Status.choices, default=Status.PLANNING
    )

    class Meta:
        verbose_name = "مشروع"
        verbose_name_plural = "المشاريع"
        ordering = ["-id"]

    def __str__(self):
        return self.name


class Contract(models.Model):
    """عقد مقاولات مرتبط بمشروع."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        ACTIVE = "ACTIVE", "ساري"
        COMPLETED = "COMPLETED", "منتهي"
        CANCELLED = "CANCELLED", "ملغى"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="contracts",
    )
    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, verbose_name="المشروع",
        related_name="contracts",
    )
    number = models.CharField("رقم العقد", max_length=64)
    title = models.CharField("عنوان العقد", max_length=255)
    amount = models.DecimalField(
        "قيمة العقد", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    start_date = models.DateField("تاريخ البداية", null=True, blank=True)
    end_date = models.DateField("تاريخ النهاية", null=True, blank=True)
    status = models.CharField(
        "الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT
    )

    class Meta:
        verbose_name = "عقد مقاولات"
        verbose_name_plural = "عقود المقاولات"
        unique_together = [("company", "number")]
        ordering = ["-id"]

    def __str__(self):
        return f"{self.number} — {self.title}"


class BOQItem(models.Model):
    """بند مقايسة (Bill of Quantities) داخل مشروع."""

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="boq_items",
    )
    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, verbose_name="المشروع",
        related_name="boq_items",
    )
    code = models.CharField("كود البند", max_length=32)
    description = models.CharField("البيان", max_length=500)
    unit = models.CharField("الوحدة", max_length=32, default="م")
    quantity = models.DecimalField(
        "الكمية", max_digits=12, decimal_places=3, default=Decimal("0")
    )
    unit_price = models.DecimalField(
        "سعر الوحدة", max_digits=15, decimal_places=2, default=Decimal("0")
    )

    class Meta:
        verbose_name = "بند مقايسة"
        verbose_name_plural = "بنود المقايسات"
        unique_together = [("project", "code")]
        ordering = ["project", "code"]

    @property
    def total(self) -> Decimal:
        return self.quantity * self.unit_price

    def __str__(self):
        return f"{self.code} — {self.description}"


class Subcontractor(models.Model):
    """مقاول باطن."""

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="subcontractors",
    )
    name = models.CharField("الاسم", max_length=255)
    phone = models.CharField("الهاتف", max_length=32, blank=True)
    specialty = models.CharField("التخصص", max_length=255, blank=True)
    tax_number = models.CharField("الرقم الضريبي", max_length=64, blank=True)
    is_active = models.BooleanField("نشط", default=True)

    class Meta:
        verbose_name = "مقاول باطن"
        verbose_name_plural = "مقاولو الباطن"
        ordering = ["name"]

    def __str__(self):
        return self.name


class ProgressBilling(models.Model):
    """مستخلص أعمال (فاتورة مرحلية) لمشروع."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        SUBMITTED = "SUBMITTED", "مقدَّم"
        APPROVED = "APPROVED", "معتمَد"
        PAID = "PAID", "مدفوع"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة",
        related_name="progress_billings",
    )
    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, verbose_name="المشروع",
        related_name="billings",
    )
    contract = models.ForeignKey(
        Contract, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="العقد", related_name="billings",
    )
    number = models.CharField("رقم المستخلص", max_length=64)
    billing_date = models.DateField("التاريخ")
    amount = models.DecimalField(
        "المبلغ", max_digits=15, decimal_places=2, default=Decimal("0")
    )
    status = models.CharField(
        "الحالة", max_length=16, choices=Status.choices, default=Status.DRAFT
    )

    class Meta:
        verbose_name = "مستخلص"
        verbose_name_plural = "المستخلصات"
        unique_together = [("company", "number")]
        ordering = ["-billing_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.amount}"
