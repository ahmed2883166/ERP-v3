"""تقرير ١٦ ديسمبر — القسم ٢، المحتملة الأولى: تحويل مخازن بين فرعين
بعدد سيريالات لا يساوي كمية البند.

المسلسل يحرس التطابق، لكن `post_warehouse_transfer` كان ينقل السيريالات
الممرَّرة كما هي بلا فحص عددها مقابل الكمية، فالمسار الخدمي المباشر
(استدعاء/استيراد/أمر داخلي) ينقل عددًا مخالفًا للرصيد الدفتري.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from retail.costing import receive_stock
from retail.models import Product, ProductSerial
from retail.tests import make_company
from warehouses.models import Warehouse, WarehouseTransfer, WarehouseTransferLine
from warehouses.services import post_warehouse_transfer


class CrossBranchSerialCountTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ", is_main=False)
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="A", name="أ", is_default=True
        )
        self.wh_b = Warehouse.objects.create(
            company=self.company, branch=self.branch2, code="B", name="ب", is_default=True
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف بالسيريال",
            sku="WT-SER-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.SERIAL,
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("3"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="wt-ser-1",
            warehouse=self.wh_a,
        )
        for serial in ("S-1", "S-2", "S-3"):
            ProductSerial.objects.create(
                company=self.company, branch=self.branch, product=self.product, serial_number=serial
            )

    def _transfer(self, quantity, serial_numbers):
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            number=f"WT-{quantity}-{len(serial_numbers)}",
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            transfer_date=datetime.date.today(),
        )
        WarehouseTransferLine.objects.create(
            transfer=transfer,
            product=self.product,
            quantity=Decimal(str(quantity)),
            serial_numbers=serial_numbers,
        )
        return transfer

    def test_fewer_serials_than_quantity_refused(self):
        transfer = self._transfer(3, ["S-1", "S-2"])
        with self.assertRaises(ValueError) as ctx:
            post_warehouse_transfer(transfer, created_by=self.user)
        self.assertIn("عدد السيريال", str(ctx.exception))
        self.assertTrue(all(s.branch_id == self.branch.pk for s in ProductSerial.objects.all()))

    def test_more_serials_than_quantity_refused(self):
        transfer = self._transfer(2, ["S-1", "S-2", "S-3"])
        with self.assertRaises(ValueError):
            post_warehouse_transfer(transfer, created_by=self.user)

    def test_duplicate_serials_refused(self):
        transfer = self._transfer(2, ["S-1", "S-1"])
        with self.assertRaises(ValueError):
            post_warehouse_transfer(transfer, created_by=self.user)

    def test_matching_serials_move(self):
        transfer = self._transfer(2, ["S-1", "S-2"])
        post_warehouse_transfer(transfer, created_by=self.user)
        moved = ProductSerial.objects.filter(serial_number__in=["S-1", "S-2"])
        self.assertTrue(all(s.branch_id == self.branch2.pk for s in moved))
        self.assertEqual(ProductSerial.objects.get(serial_number="S-3").branch_id, self.branch.pk)
