"""مراجعة 2026-12-13 — القسم الخامس/أولًا، البند 6:
حذف مخزن له أرصدة يمحو المخزون وطبقات التكلفة (CASCADE) ويترك 1200 بلا مقابل.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from retail.costing import receive_stock
from retail.models import Product, Stock
from retail.tests import make_company
from warehouses.models import Warehouse


class WarehouseDeleteGuardTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="W-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        self.warehouse = Warehouse.objects.filter(
            company=self.company, branch=self.branch
        ).first() or Warehouse.objects.create(
            company=self.company, branch=self.branch, code="MAIN-1", name="المخزن الرئيسي"
        )

    def test_delete_warehouse_with_stock_is_rejected(self):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="wh-guard",
            warehouse=self.warehouse,
        )
        self.assertTrue(Stock.objects.filter(warehouse=self.warehouse).exists())
        response = self.client.delete(f"/api/warehouses/warehouses/{self.warehouse.pk}/")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertTrue(Warehouse.objects.filter(pk=self.warehouse.pk).exists())
        self.assertEqual(Stock.objects.filter(warehouse=self.warehouse).count(), 1)

    def test_delete_empty_warehouse_still_works(self):
        empty = Warehouse.objects.create(company=self.company, branch=self.branch, code="EMPTY-1", name="مخزن فارغ")
        response = self.client.delete(f"/api/warehouses/warehouses/{empty.pk}/")
        self.assertEqual(response.status_code, 204, response.content)
