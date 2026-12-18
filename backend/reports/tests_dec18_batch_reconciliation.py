"""تقرير مطابقة رصيد المخزون مع مجموع أرصدة التشغيلات.

الفروق التي أصلحها مسح المخزون (تسوية بلا تشغيلة · مرتجع/عكس لا يمسّ
رصيد التشغيلة · استلام شحنة بلا تشغيلة) كانت تبقى مستخبية حتى يتوقف
البيع أو الصرف المحدد بالتشغيلة. هذا التقرير يكشفها أولًا بأول.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from reports.services import batch_reconciliation
from retail.costing import receive_stock
from retail.models import Product, ProductBatch
from retail.tests import make_company
from retail.tracking import receive_batch
from warehouses.models import Warehouse


class BatchReconciliationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="RC-W", name="مخزن", is_default=True
        )
        cls.batch_product = Product.objects.create(
            company=cls.company,
            name="متتبع",
            sku="RC-BATCH",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.BATCH,
        )
        cls.plain_product = Product.objects.create(
            company=cls.company,
            name="عادي",
            sku="RC-PLAIN",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        cls.batch = receive_batch(
            company=cls.company,
            branch=cls.branch,
            product=cls.batch_product,
            batch_number="RC-1",
            expiry_date=datetime.date.today() + datetime.timedelta(days=90),
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.batch_product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="rc-recv",
            warehouse=cls.warehouse,
            batch=cls.batch,
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.plain_product,
            quantity=Decimal("7"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="rc-plain",
            warehouse=cls.warehouse,
        )

    def test_matched_when_stock_equals_batches(self):
        payload = batch_reconciliation(self.company)

        self.assertEqual(payload["checked_count"], 1)
        self.assertEqual(payload["mismatch_count"], 0)
        row = payload["rows"][0]
        self.assertTrue(row["matched"])
        self.assertEqual(row["stock_quantity"], "10.000")
        self.assertEqual(row["batch_quantity"], "10.000")
        self.assertEqual(row["difference"], "0.000")

    def test_plain_products_are_out_of_scope(self):
        payload = batch_reconciliation(self.company)

        self.assertEqual([row["sku"] for row in payload["rows"]], ["RC-BATCH"])

    def test_divergence_is_reported_with_its_size(self):
        # حركة تزيد المخزون العام بلا تشغيلة: الفرق الذي كان يمرّ بلا كشف.
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.batch_product,
            quantity=Decimal("4"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="rc-drift",
            warehouse=self.warehouse,
        )

        payload = batch_reconciliation(self.company)

        self.assertEqual(payload["mismatch_count"], 1)
        row = payload["rows"][0]
        self.assertFalse(row["matched"])
        self.assertEqual(row["stock_quantity"], "14.000")
        self.assertEqual(row["batch_quantity"], "10.000")
        self.assertEqual(row["difference"], "4.000")

    def test_batch_only_quantity_is_reported_too(self):
        ProductBatch.objects.filter(pk=self.batch.pk).update(quantity=Decimal("6"))

        payload = batch_reconciliation(self.company)

        self.assertEqual(payload["mismatch_count"], 1)
        self.assertEqual(payload["rows"][0]["difference"], "4.000")

    def test_endpoint_returns_the_report(self):
        client = APIClient()
        client.force_authenticate(user=self.user)

        response = client.get(f"/api/reports/batch-reconciliation/?company={self.company.pk}")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["mismatch_count"], 0)
