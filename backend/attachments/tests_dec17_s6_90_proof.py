"""مراجعة 16 ديسمبر — البند ٩٠: سيناريو تنفيذي للمرفقات.

ثلاث شُعب: (أ) ملف يتيم بعد حذف السجل، (ب) فرع قديم بعد نقل المستند،
(ج) تنزيل بعد حذف المستند الأم. +(د) حذف المستند الأم نفسه.
"""

import os

from django.test import override_settings

from attachments.models import Attachment
from attachments.tests_scope import TEST_MEDIA, AttachmentScopeBase


@override_settings(MEDIA_ROOT=TEST_MEDIA)
class AttachmentDefectProofTests(AttachmentScopeBase):
    def test_a_deleting_the_row_removes_the_stored_file(self):
        invoice = self.invoice(self.branch, "INV-90-A")
        attachment = self.attachment(invoice, name="a.pdf")
        path = attachment.file.path
        Attachment.objects.filter(pk=attachment.pk).delete()
        self.assertFalse(os.path.exists(path), "ملف يتيم: الصف حُذف والملف باقٍ في التخزين")

    def test_b_moving_the_document_moves_the_visible_scope(self):
        invoice = self.invoice(self.branch, "INV-90-B")
        attachment = self.attachment(invoice, name="b.pdf")
        invoice.branch = self.branch2
        invoice.save(update_fields=["branch"])
        old_user = self.branch_user("att-old-90", self.branch, [("attachments", "view"), ("retail", "view")])
        new_user = self.branch_user("att-new-90", self.branch2, [("attachments", "view"), ("retail", "view")])
        self.client.force_authenticate(user=new_user)
        resp = self.client.get(f"/api/attachments/files/{attachment.pk}/download/")
        self.assertEqual(resp.status_code, 200, "الفرع الجديد لا يرى مرفق مستنده بعد النقل")
        self.client.force_authenticate(user=old_user)
        resp = self.client.get(f"/api/attachments/files/{attachment.pk}/download/")
        self.assertEqual(resp.status_code, 404, "الفرع القديم ما زال يفتح مرفقًا انتقل مستنده")

    def test_c_download_after_the_parent_document_is_gone(self):
        invoice = self.invoice(self.branch, "INV-90-C")
        attachment = self.attachment(invoice, name="c.pdf")
        invoice.delete()
        self.client.force_authenticate(user=self.admin)
        resp = self.client.get(f"/api/attachments/files/{attachment.pk}/download/")
        self.assertEqual(resp.status_code, 404, "تنزيل مرفق مستنده محذوف لم يُرفض")

    def test_d_deleting_the_parent_document_cleans_its_attachments(self):
        invoice = self.invoice(self.branch, "INV-90-D")
        attachment = self.attachment(invoice, name="d.pdf")
        path = attachment.file.path
        invoice.delete()
        self.assertFalse(
            Attachment.objects.filter(pk=attachment.pk).exists(),
            "حذف المستند الأم يترك صف المرفق يتيمًا في القاعدة",
        )
        self.assertFalse(os.path.exists(path), "حذف المستند الأم يترك ملف المرفق في التخزين")
