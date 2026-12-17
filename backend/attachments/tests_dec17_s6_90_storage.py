"""مراجعة 16 ديسمبر — البند ٩٠: لا ملف يتيم بعد حذف السجل، والتنزيل بعد
حذف المستند الأم يُرفض.
"""

import os

from django.test import override_settings

from attachments.models import Attachment
from attachments.tests_scope import TEST_MEDIA, AttachmentScopeBase


@override_settings(MEDIA_ROOT=TEST_MEDIA)
class AttachmentStorageTests(AttachmentScopeBase):
    def test_deleting_the_row_removes_the_file_from_storage(self):
        invoice = self.invoice(self.branch, "INV-90-1")
        attachment = self.attachment(invoice, name="orphan.pdf")
        path = attachment.file.path
        self.assertTrue(os.path.exists(path))
        # حذف على مستوى الكويري (لا عبر الواجهة) — الحارس إشارة post_delete.
        Attachment.objects.filter(pk=attachment.pk).delete()
        self.assertFalse(os.path.exists(path), "الملف بقي في التخزين بعد حذف السجل")
