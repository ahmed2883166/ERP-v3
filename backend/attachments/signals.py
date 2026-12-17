"""تنظيف مرفقات المستند عند حذف المستند الأم.

`Attachment` يرتبط بمستنداته برابط عام (content type + معرّف)، فحذف
المستند لا يمسّ صفوفه في قاعدة البيانات: يبقى الصف يتيمًا وملفه في
التخزين، ويُفتح بالمسار المباشر ولو اختفى المستند (تقرير 16 ديسمبر، ٩٠).
"""

from django.apps import apps
from django.contrib.contenttypes.models import ContentType
from django.db.models.signals import post_delete

from .models import ALLOWED_MODELS, Attachment


def _delete_document_attachments(sender, instance, **kwargs):
    content_type = ContentType.objects.filter(app_label=sender._meta.app_label, model=sender._meta.model_name).first()
    if content_type is None:
        return
    # حذف عبر الكويري: كل صف يمرّ بإشارة post_delete فيُحذف ملفه من التخزين.
    Attachment.objects.filter(content_type=content_type, object_id=instance.pk).delete()


def connect_document_cleanup():
    """توصيل الإشارة بكل مستند مسموح بإرفاق ملفات عليه (مرة واحدة)."""
    for app_label, model_name in ALLOWED_MODELS:
        try:
            model = apps.get_model(app_label, model_name)
        except LookupError:  # موديول غير مثبّت في هذا التنصيب.
            continue
        post_delete.connect(
            _delete_document_attachments,
            sender=model,
            dispatch_uid=f"attachments_cleanup_{app_label}_{model_name}",
            weak=False,
        )
