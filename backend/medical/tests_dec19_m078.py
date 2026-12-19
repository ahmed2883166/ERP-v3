"""M-078: نتيجة التحليل لا تُعدَّل بعد فوترة الزيارة.

قبل الإصلاح: `result_text` و`attachment_ref` قابلان للتعديل بحفظ النموذج
مباشرة (PATCH) بعد ترحيل فاتورة الزيارة، فتتغير النتيجة التي بُنيت عليها
الفاتورة والمطالبة تحت مستند مالي صادر.
"""

from medical.models import LabOrder
from medical.tests import MedicalBase


class LabResultAfterInvoiceTests(MedicalBase):
    def test_result_patch_refused_after_invoice_posted(self):
        visit, posted, _product = self._full_visit()
        order = LabOrder.objects.get(visit_id=visit["id"])
        original = order.result_text

        resp = self.client.patch(
            f"/api/medical/lab-orders/{order.pk}/", {"result_text": "نتيجة معدلة بعد الفوترة"}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        order.refresh_from_db()
        self.assertEqual(order.result_text, original)

    def test_result_patch_refused_after_draft_invoice(self):
        # نفس قاعدة الخدمة: أي فاتورة غير معكوسة تقفل النتيجة.
        visit = self._make_visit()
        lab = self._make_lab(visit["id"], price="150")
        self._record_result(lab["id"])
        self._make_invoice(visit["id"], fee="200")

        resp = self.client.patch(f"/api/medical/lab-orders/{lab['id']}/", {"result_text": "تعديل"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_record_result_after_invoice_posted_refused(self):
        visit, posted, _product = self._full_visit()
        order = LabOrder.objects.get(visit_id=visit["id"])
        resp = self.client.post(
            f"/api/medical/lab-orders/{order.pk}/record_result/",
            {"result_text": "تعديل بعد الفوترة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        order.refresh_from_db()
        self.assertNotEqual(order.result_text, "تعديل بعد الفوترة")

    def test_result_correction_before_invoice_allowed(self):
        visit = self._make_visit()
        lab = self._make_lab(visit["id"], price="150")
        self._record_result(lab["id"], "أول قراءة")
        resp = self.client.post(
            f"/api/medical/lab-orders/{lab['id']}/record_result/",
            {"result_text": "قراءة مصححة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        order = LabOrder.objects.get(pk=lab["id"])
        self.assertEqual(order.result_text, "قراءة مصححة")
        self.assertEqual(order.status, LabOrder.Status.RESULT_READY)
