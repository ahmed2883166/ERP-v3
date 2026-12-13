"""بند 15: تغيير زيارة بعد التنفيذ.

تعديل الزيارة كان ممنوعًا فقط بعد إغلاقها. لكن زيارة مفتوحة نُفِّذ فيها
عمل طبي (روشتة صُرفت، فحص له نتيجة) كان يمكن تغيير مريضها أو طبيبها أو
تاريخها — فيُنسب عمل نُفِّذ لشخص إلى زيارة شخص آخر وتُصدر الفاتورة على
من لم يُخدم.
"""

from medical.models import LabOrder, Prescription
from medical.tests import MedicalBase


class VisitChangeAfterExecutionTests(MedicalBase):
    def setUp(self):
        super().setUp()
        self.client.force_authenticate(user=self.user)

    def _second_patient(self):
        return self._make_patient(insurance="شركة أخرى", coverage="0")

    def test_patient_change_after_prescription_is_refused(self):
        visit = self._make_visit()
        product = self._make_product()
        resp = self._make_prescription(visit["id"], product)
        self.assertIsNotNone(resp)
        other = self._second_patient()
        resp = self.client.patch(
            f"/api/medical/visits/{visit['id']}/",
            {"patient": other["id"]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("بعد تنفيذ عمل طبي", str(resp.content, "utf-8"))

    def test_date_change_after_lab_order_is_refused(self):
        visit = self._make_visit()
        self._make_lab(visit["id"])
        resp = self.client.patch(
            f"/api/medical/visits/{visit['id']}/",
            {"visit_date": "2026-12-06"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_diagnosis_change_after_execution_still_allowed(self):
        visit = self._make_visit()
        self._make_lab(visit["id"])
        resp = self.client.patch(
            f"/api/medical/visits/{visit['id']}/",
            {"diagnosis": "تشخيص معدّل"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["diagnosis"], "تشخيص معدّل")

    def test_patient_change_on_empty_open_visit_allowed(self):
        visit = self._make_visit()
        other = self._second_patient()
        resp = self.client.patch(
            f"/api/medical/visits/{visit['id']}/",
            {"patient": other["id"]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Prescription.objects.count(), 0)
        self.assertEqual(LabOrder.objects.count(), 0)
