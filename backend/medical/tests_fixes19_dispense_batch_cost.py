"""fixes19: صرف الروشتة لمنتج متتبع بالتشغيلة يحمّل التكلفة على طبقة تشغيلتها.

العيب: `dispense_prescription` كان يستهلك التشغيلات بـ`consume_tracked_stock`
(أقدم صلاحية، بلا منتهية) ثم يستهلك التكلفة بـ`consume_stock` **بلا وسم
تشغيلة**، فتذهب التكلفة إلى أقدم طبقة في المخزن أياً كانت تشغيلتها —
فتشغيلة منتهية رخيصة تُحمَّل على صرف من تشغيلة أخرى، وCOGS يخرج غلط.
"""

import datetime
from decimal import Decimal

from medical.models import PrescriptionLine
from medical.services import dispense_prescription
from medical.tests import MedicalBase
from retail.costing import receive_stock
from retail.models import Product, Stock
from retail.tracking import receive_batch


class DispenseBatchCostTests(MedicalBase):
    def _batch_product(self, sku="MED-BATCH"):
        return Product.objects.create(
            company=self.company,
            name="دواء متتبع بالتشغيلة",
            sku=sku,
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.BATCH,
        )

    def _receive(self, product, batch_number, expiry, qty, cost):
        batch = receive_batch(
            company=self.company,
            branch=self.branch,
            product=product,
            batch_number=batch_number,
            expiry_date=expiry,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(str(cost)),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(str(cost)),
            source_type="test",
            source_id=f"rx-{batch_number}",
            batch=batch,
        )
        return batch

    def test_cost_follows_the_batch_that_was_actually_dispensed(self):
        visit = self._make_visit()
        product = self._batch_product()
        # تشغيلة منتهية رخيصة (٢٠) وطبقتها الأقدم — لا تُصرف — وتشغيلة
        # سارية بتكلفة ١٠٠ هي اللي بتتصرف.
        self._receive(product, "B-EXPIRED", datetime.date.today() - datetime.timedelta(days=1), 5, 20)
        self._receive(product, "B-VALID", datetime.date.today() + datetime.timedelta(days=90), 5, 100)
        rx = self._make_prescription(visit["id"], product, qty="2")

        self._dispense(rx["id"])

        line = PrescriptionLine.objects.get(prescription_id=rx["id"])
        self.assertEqual(line.total_cost, Decimal("200.00"))
        self.assertEqual(line.unit_cost, Decimal("100.00"))

    def test_missing_batch_layers_dispense_and_flag_the_batch(self):
        """تشغيلة بلا طبقات: الصرف يعدّي وتُعلَّم الشريحة (قاعدة المقاولات).

        كان الصرف يترفض باسم التشغيلة — وده كان يعطّل الدواء كله إذا
        استُلمت التشغيلة خارج محرك التكلفة. القرار الموحّد: تُستهلك طبقات
        المخزن العامة وتُسجَّل التشغيلة على البند وفي التدقيق.
        """
        visit = self._make_visit()
        product = self._batch_product(sku="MED-BATCH-2")
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="rx-no-layer",
        )
        receive_batch(
            company=self.company,
            branch=self.branch,
            product=product,
            batch_number="B-NO-LAYER",
            expiry_date=datetime.date.today() + datetime.timedelta(days=90),
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
        )
        rx = self._make_prescription(visit["id"], product, qty="2")

        dispense_prescription(rx["id"], company=self.company, actor=self.user)

        line = PrescriptionLine.objects.get(prescription_id=rx["id"])
        self.assertTrue(line.dispensed)
        self.assertGreater(line.total_cost, Decimal("0"))
        self.assertEqual([row["batch_number"] for row in line.batch_layers_missing], ["B-NO-LAYER"])

    def test_untracked_product_dispense_unchanged(self):
        visit = self._make_visit()
        product = self._make_product(sku="MED-PLAIN")
        rx = self._make_prescription(visit["id"], product, qty="2")

        self._dispense(rx["id"])

        line = PrescriptionLine.objects.get(prescription_id=rx["id"])
        self.assertEqual(line.total_cost, Decimal("100.00"))
        self.assertTrue(line.dispensed)
