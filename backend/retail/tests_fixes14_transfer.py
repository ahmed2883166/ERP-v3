"""fixes14: سيناريوهات تحويل المخازن — نقص الإغلاق، FIFO، AVG، سيريال مكرر."""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Branch
from retail.costing import receive_stock, stock_value
from retail.models import Product, ProductSerial, Stock, StockCostLayer, StockTransfer, StockTransferLine
from retail.services import post_stock_transfer, receive_stock_transfer, ship_stock_transfer
from retail.tests import make_company


class WarehouseTransferScenarioTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع وجهة", is_main=False)
        cls.today = datetime.date.today()
        cls._seq = 0

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.branch2.refresh_from_db()

    def _product(self, sku, method="FIFO", tracking=None):
        kwargs = {}
        if tracking:
            kwargs["tracking_mode"] = tracking
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method=method,
            **kwargs,
        )

    def _receive(self, product, branch, qty, cost):
        self._seq += 1
        return receive_stock(
            company=self.company,
            branch=branch,
            product=product,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(str(cost)),
            source_type="test",
            source_id=f"fx14-{self._seq}",
        )

    def _transfer(self, product, qty, **line_kwargs):
        self._seq += 1
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            number=f"TRF-FX14-{self._seq}",
            transfer_date=self.today,
        )
        line = StockTransferLine.objects.create(
            transfer=transfer, product=product, quantity=Decimal(str(qty)), **line_kwargs
        )
        return transfer, line

    def _qty(self, branch, product, warehouse=None):
        rows = Stock.objects.filter(branch=branch, product=product)
        if warehouse is not None:
            rows = rows.filter(warehouse=warehouse)
        return sum((r.quantity for r in rows), Decimal("0"))

    def test_close_short_two_stays_in_transit_then_completes(self):
        product = self._product("FX14-SHORT")
        self._receive(product, self.branch, 10, 50)
        transfer, line = self._transfer(product, 10)
        ship_stock_transfer(transfer, created_by=self.user)
        receipt = receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": line.pk, "quantity_received": "8"}],
            receipt_date=self.today,
            close_transfer=True,
            created_by=self.user,
        )
        transfer.refresh_from_db()
        line.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.RECEIVED_WITH_DISCREPANCY)
        self.assertTrue(transfer.has_discrepancy)
        self.assertEqual(receipt.lines.get().shortage_quantity, Decimal("2"))
        self.assertEqual(line.in_transit_quantity, Decimal("2"))
        # النقص ظاهر في المخزن العابر، والوجهة الفعلية عندها 8 فقط.
        self.assertEqual(self._qty(self.branch2, product, transfer.transit_warehouse), Decimal("2"))
        self.assertEqual(self._qty(self.branch2, product) - Decimal("2"), Decimal("8"))
        # وصول الوحدتين لاحقًا: استلامهما يكمل التحويل ويزيل الفرق.
        receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": line.pk, "quantity_received": "2"}],
            receipt_date=self.today,
            created_by=self.user,
        )
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.RECEIVED)
        self.assertFalse(transfer.has_discrepancy)
        self.assertEqual(self._qty(self.branch2, product, transfer.transit_warehouse), Decimal("0"))
        self.assertEqual(self._qty(self.branch2, product), Decimal("10"))

    def test_fifo_two_costs_layers_arrive_intact(self):
        product = self._product("FX14-FIFO")
        self._receive(product, self.branch, 6, 40)
        self._receive(product, self.branch, 6, 70)
        transfer, line = self._transfer(product, 10)
        ship_stock_transfer(transfer, created_by=self.user)
        receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": line.pk, "quantity_received": "10"}],
            receipt_date=self.today,
            created_by=self.user,
        )
        dest_layers = list(
            StockCostLayer.objects.filter(branch=self.branch2, product=product, quantity__gt=0)
            .exclude(warehouse=transfer.transit_warehouse)
            .order_by("id")
            .values_list("quantity", "unit_cost")
        )
        # 6×40 + 4×70 = 520 — الطبقتان وصلتا كما هما لا متوسط مخلوط.
        self.assertEqual(dest_layers, [(Decimal("6.000"), Decimal("40.0000")), (Decimal("4.000"), Decimal("70.0000"))])
        self.assertEqual(stock_value(self.company, self.branch2, product), Decimal("520.00"))
        source_layers = list(
            StockCostLayer.objects.filter(branch=self.branch, product=product, quantity__gt=0).values_list(
                "quantity", "unit_cost"
            )
        )
        self.assertEqual(source_layers, [(Decimal("2.000"), Decimal("70.0000"))])

    def test_avg_into_existing_balance_weighted_average(self):
        product = self._product("FX14-AVG", method="AVG")
        self._receive(product, self.branch, 10, 60)
        self._receive(product, self.branch2, 10, 30)
        transfer, line = self._transfer(product, 10)
        ship_stock_transfer(transfer, created_by=self.user)
        receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": line.pk, "quantity_received": "10"}],
            receipt_date=self.today,
            created_by=self.user,
        )
        dest = Stock.objects.exclude(warehouse=transfer.transit_warehouse).get(branch=self.branch2, product=product)
        # (10×30 + 10×60) / 20 = 45.
        self.assertEqual(dest.quantity, Decimal("20.000"))
        self.assertEqual(dest.average_cost, Decimal("45.0000"))
        self.assertEqual(stock_value(self.company, self.branch2, product), Decimal("900.00"))
        self.assertEqual(self._qty(self.branch, product), Decimal("0"))

    def _serial_product(self):
        product = self._product("FX14-SER", tracking=Product.TrackingMode.SERIAL)
        self._receive(product, self.branch, 3, 50)
        for number in ("S1", "S2", "S3"):
            ProductSerial.objects.create(
                company=self.company,
                branch=self.branch,
                product=product,
                serial_number=number,
                status=ProductSerial.Status.AVAILABLE,
            )
        return product

    def test_duplicate_serials_shipment_refused_no_balance_change(self):
        product = self._serial_product()
        transfer, _line = self._transfer(product, 2, serial_numbers=["S1", "S1"])
        with self.assertRaises(ValueError):
            ship_stock_transfer(transfer, created_by=self.user)
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.DRAFT)
        self.assertEqual(self._qty(self.branch, product), Decimal("3"))
        self.assertEqual(self._qty(self.branch2, product), Decimal("0"))
        serial = ProductSerial.objects.get(serial_number="S1")
        self.assertEqual(serial.status, ProductSerial.Status.AVAILABLE)
        self.assertEqual(serial.branch_id, self.branch.pk)

    def test_duplicate_serials_one_step_post_refused_no_balance_change(self):
        product = self._serial_product()
        transfer, _line = self._transfer(product, 2, serial_numbers=["S1", "S1"])
        with self.assertRaises(ValueError):
            post_stock_transfer(transfer, created_by=self.user)
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.DRAFT)
        self.assertEqual(self._qty(self.branch, product), Decimal("3"))
        self.assertEqual(self._qty(self.branch2, product), Decimal("0"))
        serial = ProductSerial.objects.get(serial_number="S1")
        self.assertEqual(serial.status, ProductSerial.Status.AVAILABLE)
        self.assertEqual(serial.branch_id, self.branch.pk)
