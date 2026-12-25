"""عكس التحويل الجزئي من الـAPI: الأكشن يمرّر الكميات (بند ١١ من الشاشة).

الخدمة `reverse_warehouse_transfer` بتدعم `quantities` (M-091) وبترجّع
الجزء المطلوب فقط، لكن أكشن `reverse` ما كانش يقرأ الكميات من الطلب
فكل عكس من الشاشة/الـAPI كان يعكس البند بالكامل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from retail.costing import receive_stock
from retail.models import Product
from retail.tests import make_company
from warehouses.models import Warehouse, WarehouseTransfer, WarehouseTransferLine
from warehouses.services import post_warehouse_transfer


class ReverseApiQuantitiesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.source = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="RA-SRC", name="مصدر", is_default=True
        )
        cls.dest = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="RA-DST", name="وجهة")
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف عكس جزئي",
            sku="RA-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            warehouse=cls.source,
            movement_date=cls.today,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _posted_transfer(self, quantity="6"):
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=self.source,
            to_warehouse=self.dest,
            number="WT-API-1",
            transfer_date=self.today,
            created_by=self.user,
        )
        line = WarehouseTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal(quantity))
        post_warehouse_transfer(transfer, created_by=self.user)
        return transfer, line

    def test_reverse_action_passes_partial_quantities(self):
        transfer, line = self._posted_transfer()

        response = self.client.post(
            f"/api/warehouses/transfers/{transfer.pk}/reverse/",
            {"reason": "إرجاع جزء", "quantities": {str(line.pk): "2"}},
            format="json",
        )

        self.assertEqual(response.status_code, 201, response.content[:400])
        payload = response.json()
        self.assertEqual(len(payload["lines"]), 1)
        self.assertEqual(Decimal(payload["lines"][0]["quantity"]), Decimal("2"), "العكس لازم يرجع ٢ لا ٦")

    def test_reverse_action_without_quantities_reverses_everything(self):
        transfer, _line = self._posted_transfer()

        response = self.client.post(
            f"/api/warehouses/transfers/{transfer.pk}/reverse/", {"reason": "إرجاع كامل"}, format="json"
        )

        self.assertEqual(response.status_code, 201, response.content[:400])
        self.assertEqual(Decimal(response.json()["lines"][0]["quantity"]), Decimal("6"))

    def test_reverse_action_rejects_bad_quantities_shape(self):
        transfer, _line = self._posted_transfer()

        response = self.client.post(
            f"/api/warehouses/transfers/{transfer.pk}/reverse/",
            {"reason": "شكل غلط", "quantities": "2"},
            format="json",
        )

        self.assertEqual(response.status_code, 400, response.content[:400])
