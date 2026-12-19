"""بند L-030 (مراجعة 18/12) — سطر روشتة بكمية صفر.

قبل الإصلاح: الكمية الوحيدة التي كانت تُفحص هي كمية السطور المخزنية داخل
`dispense`، وبعد حفظ الروشتة. فسطر بكمية صفر يُسجَّل، ويُفوتر «دواء × 0»
بسعر صفر، ويوقف صرف الروشتة كلها برسالة عن سطر واحد — بعد أن حُفظت.

بعد الإصلاح: الكمية الموجبة شرط السطر نفسه — يرفضها المسلسل (المسار
الوحيد للكتابة من الشاشة) ويرفضها `PrescriptionLine.clean()` (الإدارة
والاستيراد)، فلا يُحفظ سطر بكمية صفر أو سالبة أصلًا.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError

from medical.models import Prescription, PrescriptionLine
from medical.tests import MedicalBase


class PrescriptionZeroQuantityTests(MedicalBase):
    def setUp(self):
        super().setUp()
        self.product = self._make_product()
        self.visit = self._make_visit()

    def _prescription(self, qty):
        return self.client.post(
            "/api/medical/prescriptions/",
            {
                "visit": self.visit["id"],
                "lines": [
                    {
                        "product": self.product.pk,
                        "dosage": "قرص كل 8 ساعات",
                        "duration": "5 أيام",
                        "quantity": qty,
                    }
                ],
            },
            format="json",
        )

    def test_zero_quantity_line_is_refused_at_entry(self):
        resp = self._prescription("0")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("أكبر من صفر", str(resp.data))
        # لا روشتة ولا سطر محفوظ: الرفض قبل الكتابة لا بعدها.
        self.assertFalse(Prescription.objects.filter(visit_id=self.visit["id"]).exists())
        self.assertFalse(PrescriptionLine.objects.exists())

    def test_negative_quantity_line_is_refused_at_entry(self):
        resp = self._prescription("-2")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("أكبر من صفر", str(resp.data))
        self.assertFalse(PrescriptionLine.objects.exists())

    def test_positive_quantity_is_still_accepted(self):
        resp = self._prescription("2")
        self.assertEqual(resp.status_code, 201, resp.content)
        line = PrescriptionLine.objects.get(prescription_id=resp.data["id"])
        self.assertEqual(line.quantity, Decimal("2.00"))

    def test_flat_line_endpoint_refuses_zero_quantity(self):
        created = self._prescription("2")
        self.assertEqual(created.status_code, 201, created.content)
        resp = self.client.post(
            "/api/medical/prescription-lines/",
            {"prescription": created.data["id"], "medicine_name": "دواء خارجي", "quantity": "0"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("أكبر من صفر", str(resp.data))

    def test_patch_to_zero_quantity_is_refused(self):
        created = self._prescription("2")
        line = PrescriptionLine.objects.get(prescription_id=created.data["id"])
        resp = self.client.patch(
            f"/api/medical/prescription-lines/{line.pk}/",
            {"quantity": "0"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        line.refresh_from_db()
        self.assertEqual(line.quantity, Decimal("2.00"))

    def test_model_clean_refuses_zero_quantity(self):
        created = self._prescription("2")
        prescription = Prescription.objects.get(pk=created.data["id"])
        line = PrescriptionLine(prescription=prescription, medicine_name="دواء", quantity=Decimal("0"))
        with self.assertRaisesMessage(ValidationError, "أكبر من صفر"):
            line.full_clean()
