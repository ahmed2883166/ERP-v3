"""حقول كانت الشاشة لا ترسلها — والخادم يقبلها، فالمستند يُسجَّل ناقصًا.

تسوية المخزون: بلا `kind` كانت كل تسوية تُسجَّل «جرد» مهما كان سببها، وبلا
`notes` لا يوجد سبب مكتوب. التحويل: بلا مخزن يُنقل من المخزن الافتراضي،
والتحويل داخل الفرع نفسه كان مستحيلًا من الشاشة أصلًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from retail.models import Product, Stock, StockAdjustment, StockTransfer
from retail.tests import make_company
from warehouses.models import Warehouse


class CreateScreenFieldsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="S1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            cost_method="FIFO",
        )
        cls.today = str(datetime.date.today())
        cls.wh_a = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="A", name="مخزن أ", is_default=True
        )
        cls.wh_b = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="B", name="مخزن ب")
        # رصيد فعلي في مخزن المصدر حتى يكون للتحويل وللتسوية رصيد يقارن به.
        Stock.objects.create(
            company=cls.company,
            branch=cls.branch,
            warehouse=cls.wh_a,
            product=cls.product,
            quantity=Decimal("5"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_adjustment_keeps_its_kind_and_notes(self):
        resp = self.client.post(
            "/api/retail/adjustments/",
            {
                "company": self.company.pk,
                "branch": self.branch.pk,
                "adjustment_date": self.today,
                "kind": "ADJUSTMENT",
                "notes": "تلف أثناء التخزين",
                "lines": [{"product": self.product.pk, "counted_quantity": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        adjustment = StockAdjustment.objects.get(pk=resp.data["id"])
        self.assertEqual(adjustment.kind, "ADJUSTMENT")
        self.assertEqual(adjustment.notes, "تلف أثناء التخزين")

    def test_transfer_between_two_warehouses_of_the_same_branch(self):
        resp = self.client.post(
            "/api/retail/transfers/",
            {
                "company": self.company.pk,
                "from_branch": self.branch.pk,
                "to_branch": self.branch.pk,
                "from_warehouse": self.wh_a.pk,
                "to_warehouse": self.wh_b.pk,
                "transfer_date": self.today,
                "notes": "نقل داخلي",
                "lines": [{"product": self.product.pk, "quantity": "1"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        transfer = StockTransfer.objects.get(pk=resp.data["id"])
        self.assertEqual(transfer.from_warehouse_id, self.wh_a.pk)
        self.assertEqual(transfer.to_warehouse_id, self.wh_b.pk)
        self.assertEqual(transfer.notes, "نقل داخلي")

    def test_transfer_inside_one_branch_needs_two_different_warehouses(self):
        resp = self.client.post(
            "/api/retail/transfers/",
            {
                "company": self.company.pk,
                "from_branch": self.branch.pk,
                "to_branch": self.branch.pk,
                "from_warehouse": self.wh_a.pk,
                "to_warehouse": self.wh_a.pk,
                "transfer_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "1"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
