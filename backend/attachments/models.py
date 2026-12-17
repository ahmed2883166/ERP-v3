"""نماذج المرفقات — مرفق عام لأي مستند (رابط عام عبر content type).

التصميم: نموذج واحد Attachment برابط عام (content_type + object_id)
بدل FK لكل مستند — فالمستندات كثيرة والمرفق واحد. المستندات المسموحة
مقيّدة في ALLOWED_MODELS. الملفات تحت media/attachments/<company>/...
والتنزيل عبر واجهة API تتحقق من نطاق الشركة والفرع وصلاحية موديول
المستند (لا روابط مباشرة).
"""

import os
import re
import uuid

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.db.models.signals import post_delete
from django.dispatch import receiver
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
    ("logistics", "tripexpense"),
}


_STORED_EXTENSION = re.compile(r"^\.[a-z0-9]{1,8}$")


def attachment_upload_to(instance, filename):
    """مسار تخزين بمعرّف عشوائي — لا الاسم الأصلي.

    المسار السابق `attachments/<شركة>/<نوع>/<معرّف>/<اسم الملف>` أجزاؤه
    كلها معروفة أو قابلة للتعداد من الواجهة، فلو خُدم مجلد media يومًا
    (خادم ويب أو إعداد تطوير) صار كل ملف قابلًا للتنزيل بتخمين المسار،
    وتصادم اسمان متطابقان في مستندين. الاسم الأصلي يبقى في original_name
    للعرض، والتنزيل عبر واجهة API وحدها.
    """
    extension = os.path.splitext(os.path.basename(filename))[1].lower()
    if not _STORED_EXTENSION.match(extension):
        extension = ""
    return (
        f"attachments/{instance.company_id}/{instance.content_type.model}/"
        f"{instance.object_id}/{uuid.uuid4().hex}{extension}"
    )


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
    # فرع المستند المرفق عليه — يُملأ من المستند عند الرفع، فيرث المرفق
    # نطاق فرعه في القوائم والتنزيل بدل أن يكون مفتوحًا لكل الشركة.
    # فارغ = مستند غير معروف/محذوف، فلا يُعرض لمستخدم محدود بفرع.
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="attachments",
    )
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


@receiver(post_delete, sender=Attachment)
def delete_stored_file(sender, instance, **kwargs):
    """حذف الصف يحذف ملفه من التخزين.

    كان الحذف يمسح الصف فقط، فيبقى الملف في media بلا أي صف يشير إليه:
    تخزين يتيم لا يُنظَّف أبدًا، ولو حُذف المستند الأم بقي الملف قابلًا
    للوصول عبر مساره. أي مسار حذف (واجهة، إدارة، حذف جماعي) يمرّ هنا.
    """
    if not instance.file:
        return
    try:
        instance.file.delete(save=False)
    except OSError:  # ملف مفقود أصلًا: الحذف الصف يكفي.
        pass
