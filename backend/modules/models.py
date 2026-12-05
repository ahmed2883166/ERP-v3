"""نماذج محرك الموديولات: نوع النشاط، الموديول، وتفعيله لكل شركة."""

from django.db import models


class ActivityType(models.Model):
    """نوع نشاط (تجزئة / خدمات / نقل / طبي)."""

    code = models.CharField("الكود", max_length=32, unique=True)
    name_ar = models.CharField("الاسم بالعربية", max_length=64)
    name_en = models.CharField("الاسم بالإنجليزية", max_length=64, blank=True)
    description_ar = models.TextField("الوصف", blank=True)

    class Meta:
        verbose_name = "نوع نشاط"
        verbose_name_plural = "أنواع الأنشطة"
        ordering = ["code"]

    def __str__(self):
        return self.name_ar


class Module(models.Model):
    """موديول مسجّل في النظام (مصدره modules/registry.py)."""

    code = models.CharField("الكود", max_length=32, unique=True)
    name_ar = models.CharField("الاسم بالعربية", max_length=64)
    name_en = models.CharField("الاسم بالإنجليزية", max_length=64, blank=True)
    activity = models.ForeignKey(
        ActivityType,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="النشاط",
        related_name="modules",
    )
    version = models.CharField("الإصدار", max_length=16, default="1.0.0")
    description_ar = models.TextField("الوصف", blank=True)
    is_core = models.BooleanField("موديول نواة (لا يمكن إيقافه)", default=False)
    dependencies = models.JSONField("يعتمد على", default=list, blank=True)
    menus = models.JSONField("القوائم", default=list, blank=True)
    is_available = models.BooleanField("متاح", default=True)

    class Meta:
        verbose_name = "موديول"
        verbose_name_plural = "الموديولات"
        ordering = ["is_core", "code"]

    def __str__(self):
        return f"{self.code} — {self.name_ar}"


class CompanyModule(models.Model):
    """تفعيل موديول لشركة معيّنة."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="module_activations",
    )
    module = models.ForeignKey(
        Module,
        on_delete=models.CASCADE,
        verbose_name="الموديول",
        related_name="company_activations",
    )
    is_active = models.BooleanField("مفعّل", default=True)
    activated_at = models.DateTimeField("تاريخ التفعيل", auto_now_add=True)

    class Meta:
        verbose_name = "تفعيل موديول"
        verbose_name_plural = "تفعيلات الموديولات"
        unique_together = [("company", "module")]

    def __str__(self):
        state = "مفعّل" if self.is_active else "متوقف"
        return f"{self.company.name} — {self.module.code} ({state})"
