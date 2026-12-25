"""تشغيلة بلا طبقات تكلفة: تُصرف ولا تُوقف الدواء، وتُعلَّم الشريحة.

قبل الإصلاح كان صرف دواء متتبع بتشغيلة أُنشئت/استُلمت خارج محرك التكلفة
(بلا طبقات) يرمي «طبقات تكلفة التشغيلة غير كافية» فيتعطّل الصرف كله —
والمقاولات عندها استثناء موثّق لنفس الحالة (batch_layers_missing).
الآن الطبي على نفس القاعدة: تُستهلك طبقات المخزن العامة، وتُسجَّل
التشغيلة على بند الروشتة وفي سجل التدقيق، فلا يمرّ الصرف صامتًا.
"""

import datetime
from decimal import Decimal

from django.utils import timezone

from audit.models import AuditLog
from medical.models import PrescriptionLine
from medical.tests import MedicalBase
from retail.costing import receive_stock
from retail.models import Product, ProductBatch
from warehouses.models import Warehouse


class BatchLayersMissingTests(MedicalBase):
    def _tracked(self, sku):
        product = self._make_product(sku=sku)
        product.tracking_mode = Product.TrackingMode.BATCH
        product.save(update_fields=["tracking_mode"])
        return product

    def test_dispense_succeeds_and_flags_a_batch_without_layers(self):
        product = self._tracked("MED-NOLAYER")
        batch = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            batch_number="NOLAYER-1",
            expiry_date=timezone.localdate() + datetime.timedelta(days=200),
            quantity=Decimal("5"),
        )
        visit = self._make_visit()
        rx = self._make_prescription(visit["id"], product, qty="2")
        self._dispense(rx["id"])

        line = PrescriptionLine.objects.get(prescription_id=rx["id"], product=product)
        self.assertTrue(line.dispensed)
        self.assertGreater(line.total_cost, Decimal("0"), "التكلفة لم تُسجَّل")
        self.assertEqual(len(line.batch_layers_missing), 1)
        self.assertEqual(line.batch_layers_missing[0]["batch_number"], "NOLAYER-1")
        self.assertEqual(Decimal(line.batch_layers_missing[0]["quantity"]), Decimal("2"))
        self.assertTrue(
            AuditLog.objects.filter(action="dispense_batch_layers_missing", object_id=line.pk).exists(),
            "الصرف بلا طبقات لم يُسجَّل في التدقيق",
        )
        batch.refresh_from_db()
        self.assertEqual(batch.quantity, Decimal("3"))

    def test_batch_with_layers_is_not_flagged(self):
        product = self._tracked("MED-LAYERED")
        batch = ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            batch_number="LAYERED-1",
            expiry_date=timezone.localdate() + datetime.timedelta(days=200),
            quantity=Decimal("5"),
        )
        # استلام داخل محرك التكلفة مربوط بالتشغيلة نفسها — فلها طبقات.
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("5"),
            unit_cost=Decimal("50"),
            warehouse=Warehouse.objects.filter(company=self.company, branch=self.branch, is_default=True).first(),
            batch=batch,
        )
        visit = self._make_visit()
        rx = self._make_prescription(visit["id"], product, qty="1")
        self._dispense(rx["id"])

        line = PrescriptionLine.objects.get(prescription_id=rx["id"], product=product)
        self.assertTrue(line.dispensed)
        self.assertEqual(line.batch_layers_missing, [])
        self.assertFalse(AuditLog.objects.filter(action="dispense_batch_layers_missing", object_id=line.pk).exists())

    # ---- تحذير قبل الترحيل: لا يعدّي صامتًا، ويظهر في الشاشة ----
    def _batch_without_layers(self, sku="MED-GATE"):
        product = self._tracked(sku)
        ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            batch_number="GATE-1",
            expiry_date=timezone.localdate() + datetime.timedelta(days=200),
            quantity=Decimal("5"),
        )
        return product

    def test_dispense_requires_an_explicit_confirmation(self):
        product = self._batch_without_layers()
        visit = self._make_visit()
        rx = self._make_prescription(visit["id"], product, qty="2")
        url = f"/api/medical/prescriptions/{rx['id']}/dispense/"

        first = self.client.post(url, {}, format="json")
        self.assertEqual(first.status_code, 409, first.content)
        self.assertEqual([row["batch_number"] for row in first.data["batches"]], ["GATE-1"])
        self.assertFalse(PrescriptionLine.objects.get(prescription_id=rx["id"], product=product).dispensed)

        confirmed = self.client.post(url, {"confirm_missing_batch_layers": True}, format="json")
        self.assertEqual(confirmed.status_code, 200, confirmed.content)
        line = PrescriptionLine.objects.get(prescription_id=rx["id"], product=product)
        self.assertTrue(line.dispensed)
        self.assertEqual([row["batch_number"] for row in line.batch_layers_missing], ["GATE-1"])

    def test_precheck_lists_the_batches_before_posting(self):
        product = self._batch_without_layers(sku="MED-PRECHECK")
        visit = self._make_visit()
        rx = self._make_prescription(visit["id"], product, qty="1")

        resp = self.client.get(f"/api/medical/prescriptions/{rx['id']}/dispense_precheck/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["requires_confirmation"])
        self.assertEqual([row["batch_number"] for row in resp.data["batches"]], ["GATE-1"])
        self.assertFalse(PrescriptionLine.objects.get(prescription_id=rx["id"], product=product).dispensed)

    def test_api_exposes_the_flag_and_the_list_filters_on_it(self):
        product = self._batch_without_layers(sku="MED-FILTER")
        visit = self._make_visit()
        rx = self._make_prescription(visit["id"], product, qty="1")
        self._dispense(rx["id"])

        listed = self.client.get("/api/medical/prescriptions/?flagged=1")
        self.assertEqual(listed.status_code, 200, listed.content)
        rows = listed.data["results"] if isinstance(listed.data, dict) else listed.data
        self.assertIn(rx["id"], [row["id"] for row in rows])
        flagged_lines = [
            line
            for row in rows
            if row["id"] == rx["id"]
            for line in row.get("lines", [])
            if line.get("batch_layers_missing")
        ]
        self.assertTrue(flagged_lines, "الحقل مش ظاهر في رد الـAPI")

        counter = self.client.get("/api/medical/prescriptions/flagged_count/")
        self.assertEqual(counter.status_code, 200, counter.content)
        self.assertEqual(counter.data["count"], 1)

    def test_text_false_does_not_confirm_missing_batch_layers(self):
        """النص "false" لا يفتح بوابة التشغيلات بلا طبقات — bool("false") كانت تفتحها."""
        product = self._tracked("MED-NOLAYER-FALSE")
        ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            batch_number="NOLAYER-F",
            expiry_date=timezone.localdate() + datetime.timedelta(days=200),
            quantity=Decimal("5"),
        )
        visit = self._make_visit()
        rx = self._make_prescription(visit["id"], product, qty="1")
        resp = self.client.post(
            f"/api/medical/prescriptions/{rx['id']}/dispense/",
            {"confirm_missing_batch_layers": "false"},
            format="json",
        )
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertFalse(PrescriptionLine.objects.filter(prescription_id=rx["id"], dispensed=True).exists())

    def test_text_true_confirms_missing_batch_layers(self):
        product = self._tracked("MED-NOLAYER-TRUE")
        ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            batch_number="NOLAYER-T",
            expiry_date=timezone.localdate() + datetime.timedelta(days=200),
            quantity=Decimal("5"),
        )
        visit = self._make_visit()
        rx = self._make_prescription(visit["id"], product, qty="1")
        resp = self.client.post(
            f"/api/medical/prescriptions/{rx['id']}/dispense/",
            {"confirm_missing_batch_layers": "true"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
