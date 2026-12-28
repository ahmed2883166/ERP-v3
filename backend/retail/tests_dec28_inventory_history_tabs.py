"""٢٨/١٢ — تاب السجل على مستندات المخزون: تحويل · تسوية · جرد فعلي.

الأحداث كانت تُسجَّل في سجل التدقيق لكن بلا نقطة `/history/` للمستند، فما
كانش ليها تاب جوه الشاشة. التستات تثبّت أن الأربعة endpoints اشتغلت بنفس
الـpayload بتاع باقي المستندات (تاريخ · عملية · مستخدم · تفاصيل)، وأنها
تقرأ **نفس** سجلات التدقيق — بلا سجل مكرر ولا migration.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from core.models import Branch
from retail.costing import receive_stock
from retail.models import Product, Stock
from retail.tests import make_company
from warehouses.models import Warehouse


class InventoryHistoryTabTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch_b = Branch.objects.create(company=cls.company, name="فرع ب", is_main=False)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف سجل",
            sku="HIS-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        Stock.objects.get_or_create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            defaults={"quantity": Decimal("10")},
        )

    def _history(self, path, doc_id):
        resp = self.client.get(f"{path}/{doc_id}/history/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _assert_single_line_payload(self, entries, resource_type, doc_id):
        # نفس أحداث سجل التدقيق بالعدد نفسه: مفيش سجل مكرر للتاب.
        logged = AuditLog.objects.filter(
            company=self.company, resource_type=resource_type, object_id=doc_id
        ).count()
        self.assertEqual(len(entries), logged)
        self.assertTrue(entries, "السجل فاضي — التاب مش هيبان")
        first = entries[0]
        # نفس شكل باقي المستندات: عملية عربية + مستخدم بالاسم + تاريخ.
        self.assertTrue(first.get("action_label"))
        self.assertTrue(first.get("user_name") and first["user_name"] != "—")
        self.assertTrue(first.get("created_at"))
        self.assertIn("details", first)

    def test_stock_transfer_history(self):
        created = self.client.post(
            "/api/retail/transfers/",
            {
                "from_branch": self.branch.pk,
                "to_branch": self.branch_b.pk,
                "transfer_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "5"}],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        entries = self._history("/api/retail/transfers", created.data["id"])
        self._assert_single_line_payload(entries, "stock_transfer", created.data["id"])
        self.assertEqual(entries[0]["action"], "create")

    def test_stock_adjustment_history(self):
        created = self.client.post(
            "/api/retail/adjustments/",
            {
                "branch": self.branch.pk,
                "kind": "ADJUSTMENT",
                "adjustment_date": self.today,
                "lines": [{"product": self.product.pk, "counted_quantity": "8"}],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        entries = self._history("/api/retail/adjustments", created.data["id"])
        self._assert_single_line_payload(entries, "stock_adjustment", created.data["id"])
        self.assertEqual(entries[0]["action"], "create")

    def test_stock_count_history(self):
        created = self.client.post(
            "/api/retail/stock-counts/",
            {
                "branch": self.branch.pk,
                "count_date": self.today,
                "lines": [{"product": self.product.pk}],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        entries = self._history("/api/retail/stock-counts", created.data["id"])
        self._assert_single_line_payload(entries, "stock_count_session", created.data["id"])
        self.assertEqual(entries[0]["action"], "create")

    def test_warehouse_transfer_history(self):
        warehouse_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="HIS-A", name="مخزن أ"
        )
        warehouse_b = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="HIS-B", name="مخزن ب"
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="HIS-OPEN",
            warehouse=warehouse_a,
        )
        created = self.client.post(
            "/api/warehouses/transfers/",
            {
                "branch": self.branch.pk,
                "from_warehouse": warehouse_a.pk,
                "to_warehouse": warehouse_b.pk,
                "transfer_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "4"}],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        entries = self._history("/api/warehouses/transfers", created.data["id"])
        self._assert_single_line_payload(entries, "warehouse_transfer", created.data["id"])
        self.assertEqual(entries[0]["action"], "create")
