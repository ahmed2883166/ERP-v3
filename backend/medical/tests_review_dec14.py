"""مراجعة 14/12/2026 — حذف زيارة صُرف لها دواء من المخزون.

الثغرة: حذف الزيارة كان يمسح الروشتة وسطورها بقاعدة CASCADE، ويبقى قيد
تكلفة الدواء المصروف (مدين 5000) في الدفتر بلا مستند مصدر. نفس قاعدة
عكس الفاتورة بعد الصرف: الزيارة تُلغى ولا تُحذف.
"""

from medical.models import Visit
from medical.tests import MedicalBase


class VisitDeleteWithDispensedMedicineTests(MedicalBase):
    def test_visit_with_dispensed_medicine_cannot_be_deleted(self):
        visit = self._make_visit()
        product = self._make_product()
        rx = self._make_prescription(visit["id"], product, qty="2")
        self._dispense(rx["id"])
        resp = self.client.delete(f"/api/medical/visits/{visit['id']}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("دواء", resp.content.decode())
        self.assertTrue(Visit.objects.filter(pk=visit["id"]).exists())
