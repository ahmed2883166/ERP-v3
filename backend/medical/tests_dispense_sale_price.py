"""سعر بيع الدواء وقت الصرف لا وقت الفوترة."""

from decimal import Decimal

from medical.models import PrescriptionLine
from medical.tests import MedicalBase


class DispenseSalePriceTests(MedicalBase):
    def test_invoice_uses_dispense_time_sale_price(self):
        # صُرف الدواء وسعر بيعه 100؛ ثم تغيّر السعر إلى 130 قبل الفوترة
        # → الفاتورة تحاسب 2 × 100 = 200 (لا 260)، والإجمالي 400 مع
        # رسوم كشف 200.
        visit = self._make_visit()
        product = self._make_product()  # sale=100, qty stock 10 @ cost 50
        rx = self._make_prescription(visit["id"], product, qty="2")
        dispensed = self._dispense(rx["id"])
        line = PrescriptionLine.objects.get(prescription_id=rx["id"])
        self.assertTrue(line.dispensed)
        self.assertEqual(line.unit_sale_price, Decimal("100.00"))
        self.assertEqual(dispensed["lines"][0]["unit_sale_price"], "100.00")
        product.sale_price = Decimal("130")
        product.save(update_fields=["sale_price"])
        invoice = self._make_invoice(visit["id"], fee="200")
        posted = self._post_invoice(invoice["id"])
        medicine = [l for l in posted["lines"] if l["kind"] == "MEDICINE"]
        self.assertEqual(len(medicine), 1)
        self.assertEqual(medicine[0]["amount"], "200.00")
        self.assertEqual(posted["total_amount"], "400.00")

    def test_legacy_line_without_stored_price_falls_back_to_current_price(self):
        # سطر مصروف قبل هذا التغيير (سعر مخزن NULL) → يعود إلى سعر
        # البيع الحالي 130: 2 × 130 = 260، والإجمالي 460.
        visit = self._make_visit()
        product = self._make_product()
        rx = self._make_prescription(visit["id"], product, qty="2")
        self._dispense(rx["id"])
        PrescriptionLine.objects.filter(prescription_id=rx["id"]).update(unit_sale_price=None)
        product.sale_price = Decimal("130")
        product.save(update_fields=["sale_price"])
        invoice = self._make_invoice(visit["id"], fee="200")
        posted = self._post_invoice(invoice["id"])
        medicine = [l for l in posted["lines"] if l["kind"] == "MEDICINE"]
        self.assertEqual(medicine[0]["amount"], "260.00")
        self.assertEqual(posted["total_amount"], "460.00")
