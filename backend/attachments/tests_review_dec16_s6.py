"""مراجعة 16 ديسمبر — القسم 6، البند 18 (90): المرفقات.

قبل الإصلاح: حذف المرفق يمسح الصف فقط ويترك الملف في التخزين (ملف يتيم)،
ونقل المستند لفرع آخر يترك `Attachment.branch` القديم فيظهر المرفق للفرع
القديم ويختفي عن الجديد، والتنزيل يفتح الملف بعد حذف المستند الأم.
"""

import os
from decimal import Decimal

from django.test import override_settings

from attachments.models import Attachment
from attachments.tests_scope import TEST_MEDIA, AttachmentScopeBase
from core.models import Branch
from partners.services import create_customer_with_opening


@override_settings(MEDIA_ROOT=TEST_MEDIA)
class AttachmentLifecycleTests(AttachmentScopeBase):
    def setUp(self):
        super().setUp()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثالث")
        self.other_customer = create_customer_with_opening(
            company=self.company, name="عميل آخر", opening_balance=Decimal("0")
        )

    def test_deleting_an_attachment_removes_the_stored_file(self):
        invoice = self.invoice(self.branch, "INV-DEL-1")
        attachment = self.attachment(invoice, name="del.pdf")
        path = attachment.file.path
        self.assertTrue(os.path.exists(path))
        resp = self.client.delete(f"/api/attachments/files/{attachment.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(Attachment.objects.filter(pk=attachment.pk).exists())
        self.assertFalse(os.path.exists(path), "ملف المرفق بقي في التخزين بعد حذف الصف")

    def test_moving_the_document_moves_the_attachment_scope(self):
        invoice = self.invoice(self.branch, "INV-MOVE-1")
        attachment = self.attachment(invoice, name="move.pdf")
        invoice.branch = self.branch2
        invoice.save(update_fields=["branch"])

        old_branch_user = self.branch_user("att-old", self.branch, [("attachments", "view"), ("retail", "view")])
        new_branch_user = self.branch_user("att-new", self.branch2, [("attachments", "view"), ("retail", "view")])
        self.client.force_authenticate(user=old_branch_user)
        rows = self.client.get("/api/attachments/files/").data
        rows = rows["results"] if isinstance(rows, dict) else rows
        self.assertEqual([row["id"] for row in rows], [])

        self.client.force_authenticate(user=new_branch_user)
        rows = self.client.get("/api/attachments/files/").data
        rows = rows["results"] if isinstance(rows, dict) else rows
        self.assertEqual([row["id"] for row in rows], [attachment.pk])

    def test_download_is_refused_after_the_parent_document_is_deleted(self):
        invoice = self.invoice(self.branch, "INV-GONE-1")
        attachment = self.attachment(invoice, name="gone.pdf")
        invoice.delete()
        resp = self.client.get(f"/api/attachments/files/{attachment.pk}/download/")
        self.assertEqual(resp.status_code, 404, resp.content)
