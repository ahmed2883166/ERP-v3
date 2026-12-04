"""نماذج النسخ الاحتياطي والتصفير — طلب تصفير واحد لكل تأكيد.

طلب التصفير رمز لمرة واحدة (10 دقائق) يربط التصفير بنسخة احتياطية
تلقائية أُخذت لحظة الطلب، وباسم الشركة المطلوب كتابته، وبكلمة سر
مدير الشركة التي تُتحقق عند التأكيد. الرمز نفسه لا يُخزَّن —
يُخزَّن تجزئة SHA-256 منه فقط.
"""
from django.conf import settings
from django.db import models


class ResetRequest(models.Model):
    """طلب تصفير معلّق بانتظار التأكيد (كلمة السر + كتابة اسم الشركة)."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        verbose_name="المستخدم", related_name="reset_requests",
    )
    token_hash = models.CharField(
        "تجزئة الرمز", max_length=64, unique=True, db_index=True,
    )
    company_name = models.CharField("اسم الشركة المطلوب كتابته", max_length=255)
    company_id = models.PositiveIntegerField("معرّف الشركة", null=True, blank=True)
    # النسخة الاحتياطية التلقائية التي أُخذت لحظة الطلب.
    backup_filename = models.CharField("ملف النسخة الاحتياطية", max_length=128)
    backup_size = models.BigIntegerField("حجم النسخة (بايت)", default=0)
    backup_created_at = models.DateTimeField("وقت إنشاء النسخة")
    created_at = models.DateTimeField("وقت الطلب", auto_now_add=True)
    expires_at = models.DateTimeField("تنتهي الصلاحية")
    used_at = models.DateTimeField("وقت التنفيذ", null=True, blank=True)

    class Meta:
        verbose_name = "طلب تصفير"
        verbose_name_plural = "طلبات التصفير"
        ordering = ("-created_at",)

    def __str__(self):
        return f"تصفير {self.company_name} — {self.created_at:%Y-%m-%d %H:%M}"

    @property
    def is_used(self):
        return self.used_at is not None
