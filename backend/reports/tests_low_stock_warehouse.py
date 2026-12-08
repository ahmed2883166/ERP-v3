"""تنبيه إعادة الطلب على إجمالي الفرع، مع تعريف كل مخزن في التقرير."""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from purchasing.tests import make_company
from reports.services import dashboard_summary, stock_report
from retail.models import Product, Stock
from warehouses.models import Warehouse


class LowStockWarehouseReportTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف بمخزنين",
            sku="LOW-2WH",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            reorder_level=Decimal("10"),
        )
        self.warehouse_a = Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code="WH-A",
            name="المخزن الرئيسي",
        )
        self.warehouse_b = Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code="WH-B",
            name="المخزن الفرعي",
        )
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse_a,
            product=self.product,
            quantity=Decimal("5"),
        )
        self.stock_b = Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse_b,
            product=self.product,
            quantity=Decimal("7"),
        )

    def test_branch_total_above_reorder_level_is_not_low(self):
        result = stock_report(self.company, branch_id=self.branch.pk)

        self.assertEqual(len(result["rows"]), 2)
        rows = {row["warehouse_id"]: row for row in result["rows"]}
        self.assertEqual(rows[self.warehouse_a.pk]["warehouse_name"], "المخزن الرئيسي")
        self.assertEqual(rows[self.warehouse_a.pk]["warehouse_code"], "WH-A")
        self.assertEqual(rows[self.warehouse_b.pk]["warehouse_name"], "المخزن الفرعي")
        self.assertEqual(rows[self.warehouse_b.pk]["warehouse_code"], "WH-B")
        for row in result["rows"]:
            self.assertEqual(Decimal(row["branch_quantity"]), Decimal("12"))
            self.assertFalse(row["low_stock"])

        self.assertEqual(dashboard_summary(self.company, branch=self.branch)["low_stock"], [])

        response = self.client.get("/api/retail/stock/", {"low_stock": "1"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["results"], [])

        response = self.client.get("/api/retail/stock/")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(len(response.data["results"]), 2)
        for row in response.data["results"]:
            self.assertEqual(Decimal(row["branch_quantity"]), Decimal("12"))
            self.assertFalse(row["low_stock"])

    def test_branch_total_at_reorder_level_is_low_for_each_warehouse_row(self):
        self.stock_b.quantity = Decimal("5")
        self.stock_b.save(update_fields=["quantity"])

        result = stock_report(self.company, branch_id=self.branch.pk)
        self.assertEqual(len(result["rows"]), 2)
        for row in result["rows"]:
            self.assertEqual(Decimal(row["branch_quantity"]), Decimal("10"))
            self.assertTrue(row["low_stock"])

        dashboard_rows = dashboard_summary(self.company, branch=self.branch)["low_stock"]
        self.assertEqual(
            {row["warehouse_id"] for row in dashboard_rows},
            {self.warehouse_a.pk, self.warehouse_b.pk},
        )

        response = self.client.get("/api/retail/stock/", {"low_stock": "1"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(len(response.data["results"]), 2)
        self.assertEqual(
            {row["warehouse"] for row in response.data["results"]},
            {self.warehouse_a.pk, self.warehouse_b.pk},
        )
        for row in response.data["results"]:
            self.assertEqual(Decimal(row["branch_quantity"]), Decimal("10"))
            self.assertTrue(row["low_stock"])
