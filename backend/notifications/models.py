"""سجل البريد الإلكتروني المُرسَل — كل رسالة تُسجَّل بنجاحها أو فشلها."""

from django.db import models


class EmailLog(models.Model):
    """سجل رسالة بريد واحدة."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "قيد الإرسال"
        SENT = "SENT", "أُرسلت"
        FAILED = "FAILED", "فشلت"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="email_logs",
    )
    to = models.EmailField("إلى")
    subject = models.CharField("الموضوع", max_length=255)
    event = models.CharField("الحدث", max_length=64, blank=True)
    related_type = models.CharField("نوع المصدر", max_length=64, blank=True)
    related_id = models.CharField("معرّف المصدر", max_length=64, blank=True)
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.PENDING)
    error = models.TextField("الخطأ", blank=True)
    created_at = models.DateTimeField("وقت الإرسال", auto_now_add=True)

    class Meta:
        verbose_name = "سجل بريد"
        verbose_name_plural = "سجل البريد"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.to} — {self.subject} ({self.get_status_display()})"
