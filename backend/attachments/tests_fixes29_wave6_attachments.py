"""fixes29 wave6 — المرفقات: ملف مفقود من التخزين يرد 404 لا 500، فحص الحجم
قبل قراءة الملف كله، وقصّ الاسم الأصلي لطول العمود."""

from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile

from attachments.models import Attachment
from retail.tests_bundle_b import BundleBBase


class AttachmentStorageAndSizeTests(BundleBBase):
    def _upload(self, object_id, name="doc.pdf", content=b"%PDF-fake", content_type="application/pdf"):
        upload = SimpleUploadedFile(name, content, content_type=content_type)
        return self.client.post(
            "/api/attachments/files/",
            {"model": "retail.salesinvoice", "object_id": object_id, "file": upload},
            format="multipart",
        )

    def test_missing_file_on_storage_returns_404(self):
        inv = self._post_invoice(qty="1")
        resp = self._upload(inv["id"])
        self.assertEqual(resp.status_code, 201, resp.content)
        attachment = Attachment.objects.get(pk=resp.data["id"])
        # الملف موجود على القرص — نحذفه لمحاكاة تنظيف/نقل التخزين.
        attachment.file.storage.delete(attachment.file.name)
        resp = self.client.get(f"/api/attachments/files/{attachment.pk}/download/")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertIn("التخزين", str(resp.json()["detail"]))

    def test_oversized_upload_is_rejected_before_reading_the_file(self):
        inv = self._post_invoice(qty="1")
        # حد الحجم يُصغَّر بدل تزوير upload.size (التزوير يكسر ترميز multipart)،
        # والملف 9 بايت: أكبر من الحد وأصغر من أي قراءة.
        with (
            patch("attachments.views.MAX_SIZE_BYTES", 4),
            patch("attachments.views._content_matches_extension") as sniff,
        ):
            sniff.side_effect = AssertionError("فحص المحتوى اتنفّذ قبل فحص الحجم")
            resp = self._upload(inv["id"])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("10", str(resp.json()["detail"]))
        self.assertFalse(sniff.called)

    def test_long_file_name_is_truncated_to_the_column_length(self):
        # حارس لا إثبات خطأ: Django نفسه يقصّ اسم الملف في محلّل multipart
        # إلى 255 (FILE_NAME_MAX_LENGTH)، فالحالة غير قابلة للوصول عبر الـAPI
        # اليوم. القصّ في الواجهة يبقى دفاعًا لو تغيّر ذلك أو جاء الاسم من
        # مسار آخر (استيراد/إصلاح يدوي).
        inv = self._post_invoice(qty="1")
        long_name = ("a" * 300) + ".pdf"
        resp = self._upload(inv["id"], name=long_name)
        self.assertEqual(resp.status_code, 201, resp.content)
        attachment = Attachment.objects.get(pk=resp.data["id"])
        self.assertEqual(len(attachment.original_name), 255)
        self.assertTrue(attachment.original_name.endswith(".pdf"))
