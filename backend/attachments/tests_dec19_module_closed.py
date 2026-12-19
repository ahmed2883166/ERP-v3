"""M-030 (جزء المرفقات) — تعطيل موديول يغلق مرفقات مستنداته.

الواجهات ترفض الطلب على موديول معطّل، لكن مرفقات مستنداته كانت تُقرأ
وتُنزَّل وتُرفع بصلاحية ``attachments`` وحدها: تعطيل «الموارد البشرية» أو
«التجارة» يخفي شاشته ويترك عقود الموظفين وفواتيره مفتوحة من الباب الجانبي.

بقية البند (دفتر اليومية والتقارير وسجل التدقيق) ليست هنا: قيود الموديول
المعطّل تبقى في الميزان — إخفاؤها يكسر مطابقة القوائم. تحتاج قرارًا
(انظر تقرير M-030).
"""

from modules.services import deactivate_module

from attachments.tests_scope import AttachmentScopeBase


class DisabledModuleAttachmentsTests(AttachmentScopeBase):
    def setUp(self):
        super().setUp()
        self.sales_invoice = self.invoice(self.branch, "INV-MOD-1")
        self.document = self.attachment(self.sales_invoice, name="فاتورة.pdf")

    def test_attachment_is_visible_while_the_module_is_active(self):
        resp = self.client.get("/api/attachments/files/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn(self.document.pk, [row["id"] for row in resp.data["results"]])

    def test_disabling_the_module_hides_its_attachments(self):
        deactivate_module(self.company, "retail")
        resp = self.client.get("/api/attachments/files/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertNotIn(self.document.pk, [row["id"] for row in resp.data["results"]])

    def test_disabling_the_module_closes_the_download(self):
        deactivate_module(self.company, "retail")
        resp = self.client.get(f"/api/attachments/files/{self.document.pk}/download/")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_disabling_the_module_refuses_new_uploads(self):
        deactivate_module(self.company, "retail")
        resp = self.upload("retail.salesinvoice", self.sales_invoice.pk, name="ملف-جديد.pdf")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("غير مفعّلة", str(resp.content, "utf-8"))
