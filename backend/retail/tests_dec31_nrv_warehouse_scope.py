"""تقييم NRV لمخزن لا يعيد تسعير بضاعة مخزن آخر في نفس الفرع (٣١ ديسمبر).

`apply_nrv_write_down` كان يخفّض `ProductBatch.unit_cost` لكل تشغيلات الصنف
في **الفرع** بغض النظر عن المخزن المُقيَّم: تقييم مخزن أ يخفّض تكلفة بضاعة
سليمة في مخزن ب. الأثر: قيمة مخزون ب تقرأ أقل من حقيقتها، وتسويات الزيادة
اللاحقة عليه تُقيَّم بالتكلفة المخفَّضة، وفرق بين تقييم المخزون وحساب 1200.

النطاق الصحيح = المخزن المُقيَّم: تشغيلة رصيدها كله في ذلك المخزن تُخفَّض،
وتشغيلة لها رصيد في مخزن آخر (أو موزّعة بين مخزنين) تبقى بتكلفتها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.costing import receive_stock
from accounting.models import JournalLine
from retail.models import InventoryValuationAssessment, Product, Stock, StockCostLayer
from retail.services import post_nrv_assessment, reverse_nrv_assessment
from retail.tests import make_company
from retail.tracking import receive_batch
from warehouses.models import Warehouse


class NrvWarehouseScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.warehouse_a = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="NRV-A", name="مخزن أ", is_default=True
        )
        cls.warehouse_b = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="NRV-B", name="مخزن ب")
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف تقييم مخزني",
            sku="NRV-SCOPE-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.BATCH,
        )
        cls._seq = 0

    def _batch_in(self, warehouse, batch_number, quantity, unit_cost):
        batch = receive_batch(
            company=self.company,
            branch=self.branch,
            product=self.product,
            batch_number=batch_number,
            expiry_date=self.today + datetime.timedelta(days=120),
            quantity=Decimal(str(quantity)),
            unit_cost=Decimal(str(unit_cost)),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal(str(quantity)),
            unit_cost=Decimal(str(unit_cost)),
            source_type="test",
            source_id=f"recv-{batch_number}-{warehouse.code}",
            warehouse=warehouse,
            batch=batch,
        )
        return batch

    def _assessment(self, nrv, warehouse):
        self._seq += 1
        return InventoryValuationAssessment.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            warehouse=warehouse,
            number=f"NRV-SCOPE-{self._seq}",
            assessment_date=self.today,
            nrv_per_unit=Decimal(str(nrv)),
        )

    def test_valuing_one_warehouse_leaves_the_other_batch_cost_untouched(self):
        batch_a = self._batch_in(self.warehouse_a, "SCOPE-A1", 5, 100)
        batch_b = self._batch_in(self.warehouse_b, "SCOPE-B1", 5, 100)

        post_nrv_assessment(self._assessment(70, self.warehouse_a), created_by=self.user)

        batch_a.refresh_from_db()
        batch_b.refresh_from_db()
        self.assertEqual(batch_a.unit_cost, Decimal("70.0000"), "تشغيلة المخزن المُقيَّم تُخفَّض")
        self.assertEqual(batch_b.unit_cost, Decimal("100.0000"), "تشغيلة مخزن لم يُقيَّم تبقى بتكلفتها")

    def test_layers_of_the_untouched_warehouse_keep_their_cost(self):
        self._batch_in(self.warehouse_a, "SCOPE-A2", 5, 100)
        self._batch_in(self.warehouse_b, "SCOPE-B2", 5, 100)

        post_nrv_assessment(self._assessment(70, self.warehouse_a), created_by=self.user)

        layers_b = StockCostLayer.objects.filter(
            company=self.company, branch=self.branch, product=self.product, warehouse=self.warehouse_b
        )
        value_b = sum((layer.quantity * layer.unit_cost for layer in layers_b), Decimal("0"))
        self.assertEqual(value_b, Decimal("500"), "قيمة مخزون ب لم تتغير")

    def test_batch_split_across_two_warehouses_is_not_recosted(self):
        batch = self._batch_in(self.warehouse_a, "SCOPE-SPLIT", 3, 100)
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("2"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="recv-SCOPE-SPLIT-NRV-B",
            warehouse=self.warehouse_b,
            batch=batch,
        )

        post_nrv_assessment(self._assessment(70, self.warehouse_a), created_by=self.user)

        batch.refresh_from_db()
        self.assertEqual(batch.unit_cost, Decimal("100.0000"), "تشغيلة موزّعة بين مخزنين لا تُعاد تسعيرها لمخزن واحد")

    def test_reversal_restores_only_what_the_assessment_changed(self):
        batch_a = self._batch_in(self.warehouse_a, "SCOPE-A3", 5, 100)
        batch_b = self._batch_in(self.warehouse_b, "SCOPE-B3", 5, 100)
        assessment = post_nrv_assessment(self._assessment(70, self.warehouse_a), created_by=self.user)

        reverse_nrv_assessment(assessment, created_by=self.user)

        batch_a.refresh_from_db()
        batch_b.refresh_from_db()
        self.assertEqual(batch_a.unit_cost, Decimal("100.0000"))
        self.assertEqual(batch_b.unit_cost, Decimal("100.0000"))

    def test_account_1200_matches_the_valuation_of_the_valued_warehouse_only(self):
        self._batch_in(self.warehouse_a, "SCOPE-A4", 5, 100)
        self._batch_in(self.warehouse_b, "SCOPE-B4", 5, 100)

        assessment = post_nrv_assessment(self._assessment(70, self.warehouse_a), created_by=self.user)

        self.assertEqual(assessment.adjustment_amount, Decimal("150.00"), "٥ × (١٠٠−٧٠) للمخزن المُقيَّم وحده")
        credits = JournalLine.objects.filter(entry=assessment.journal_entry, account__code="1200")
        self.assertEqual(sum((line.credit for line in credits), Decimal("0")), Decimal("150.00"), "١٢٠٠ يطابق التقييم")
        stock_b = Stock.objects.get(
            company=self.company, branch=self.branch, warehouse=self.warehouse_b, product=self.product
        )
        self.assertEqual(stock_b.book_value, Decimal("500.00"), "قيمة مخزون ب الدفترية لم تتغير")
