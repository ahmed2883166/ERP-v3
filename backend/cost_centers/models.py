"""نماذج مراكز التكلفة — المصروف التحليلي.

مركز التكلفة بُعد تحليلي اختياري على سطور القيود (حسابات 6xxx
أساسًا): كل مصروف يُسند إلى مركز أو يبقى «بدون مركز تكلفة».
قائمة مسطحة بلا هرمية في v1؛ كل شركة تعرّف مراكزها بنفسها
(لا بذرة افتراضية).
"""

from django.db import models


class CostCenter(models.Model):
    """مركز تكلفة."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="cost_centers",
    )
    code = models.CharField("الكود", max_length=32)
    name = models.CharField("الاسم", max_length=255)
    is_active = models.BooleanField("نشط", default=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مركز تكلفة"
        verbose_name_plural = "مراكز التكلفة"
        unique_together = [("company", "code")]
        ordering = ["company", "code"]

    def __str__(self):
        return f"{self.code} — {self.name}"
