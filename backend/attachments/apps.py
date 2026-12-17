from django.apps import AppConfig


class AttachmentsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "attachments"
    verbose_name = "المرفقات"

    def ready(self):
        # حذف المستند الأم يحذف مرفقاته: الرابط عام (content type + معرّف)
        # فلا cascade في قاعدة البيانات، وكان الصف — وملفه في التخزين —
        # يبقى بعد حذف المستند (تقرير 16 ديسمبر، البند ٩٠).
        from .signals import connect_document_cleanup

        connect_document_cleanup()
