"""نماذج المرفقات — مرفق عام لأي مستند (رابط عام عبر content type).

التصميم: نموذج واحد Attachment برابط عام (content_type + object_id)
بدل FK لكل مستند — فالمستندات كثيرة والمرفق واحد. المستندات المسموحة
مقيّدة في ALLOWED_MODELS. الملفات تحت media/attachments/<company>/...
والتنزيل عبر واجهة API تتحقق من نطاق الشركة (لا روابط مباشرة).
"""

import os

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models

ALLOWED_EXTENSIONS = {"pdf", "jpg", "jpeg", "png", "xlsx", "xls", "docx", "doc"}
MAX_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB

# (app_label, model) المسموح إرفاق ملفات عليها.
ALLOWED_MODELS = {
    ("retail", "salesinvoice"),
    ("purchasing", "purchaseinvoice"),
    ("retail", "salesorder"),
    ("purchasing", "purchaseorder"),
    ("cheques", "cheque"),
    ("hr", "employee"),
    ("assets", "asset"),
    ("services", "servicecontract"),
    ("services", "serviceorder"),
    ("logistics", "waybill"),
    ("logistics", "ownerclaim"),
    ("logistics", "waybillextracharge"),
}


def attachment_upload_to(instance, filename):
    name = os.path.basename(filename)
    return f"attachments/{instance.company_id}/{instance.content_type.model}/{instance.object_id}/{name}"


class Attachment(models.Model):
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="attachments",
    )
    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        verbose_name="نوع المستند",
    )
    object_id = models.PositiveIntegerField("معرّف المستند")
    document = GenericForeignKey("content_type", "object_id")
    file = models.FileField("الملف", upload_to=attachment_upload_to)
    original_name = models.CharField("اسم الملف الأصلي", max_length=255)
    size = models.PositiveIntegerField("الحجم (بايت)", default=0)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="رفعه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مرفق"
        verbose_name_plural = "المرفقات"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.original_name} ({self.company.name})"
