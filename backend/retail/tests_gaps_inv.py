"""اختبارات فجوات المخزون: تقييم NRV + تحويل بخطوتين (شحن/استلام)."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from core.models import Branch
from retail.costing import consume_stock, receive_stock, stock_value
from retail.models import (
    InventoryValuationAssessment,
    Product,
    ProductBatch,
    ProductSerial,
    Stock,
    StockCostLayer,
    StockTransfer,
    StockTransferLine,
)
from retail.services import (
    post_nrv_assessment,
    post_stock_transfer,
    receive_stock_transfer,
    reverse_nrv_assessment,
    ship_stock_transfer,
)
from retail.tests import make_company


def _journal_amounts(entry):
    rows = {}
    for line in JournalLine.objects.filter(entry=entry).select_related("account"):
        rows[line.account.code] = (line.debit, line.credit)
    return rows


class NrvTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.fifo = Product.objects.create(
            company=cls.company,
            name="صنف FIFO",
            sku="NRV-F",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        cls.avg = Product.objects.create(
            company=cls.company,
            name="صنف AVG",
            sku="NRV-A",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.avg.refresh_from_db()
        self.fifo.refresh_from_db()

    def _receive(self, product, qty, cost):
        return receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(str(qty)),
            unit_cost=Decimal(str(cost)),
            source_type="test",
            source_id=f"{product.sku}-{qty}-{cost}",
        )

    def _assessment(self, product, nrv):
        return InventoryValuationAssessment.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            number=f"NRV-T-{product.sku}-{nrv}",
            assessment_date=self.today,
            nrv_per_unit=Decimal(str(nrv)),
        )

    def test_fifo_write_down_journal_and_future_cogs(self):
        self._receive(self.fifo, 10, 50)
        self._receive(self.fifo, 10, 70)
        assessment = post_nrv_assessment(self._assessment(self.fifo, 60), created_by=self.user)
        # قبل 1200، بعد 10×50 + 10×60 = 1100، تخفيض 100.
        self.assertEqual(assessment.book_value_before, Decimal("1200.00"))
        self.assertEqual(assessment.book_value_after, Decimal("1100.00"))
        self.assertEqual(assessment.adjustment_amount, Decimal("100.00"))
        self.assertEqual(assessment.quantity, Decimal("20"))
        rows = _journal_amounts(assessment.journal_entry)
        self.assertEqual(rows["5200"], (Decimal("100.00"), Decimal("0")))
        self.assertEqual(rows["1200"], (Decimal("0"), Decimal("100.00")))
        self.assertEqual(stock_value(self.company, self.branch, self.fifo), Decimal("1100.00"))
        # تكلفة البيع لاحقًا بالقيمة المخفَّضة: 10×50 + 5×60.
        cogs = consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.fifo,
            quantity=Decimal("15"),
            source_type="test",
            source_id="nrv-sell",
        )
        self.assertEqual(cogs, Decimal("800.00"))

    def test_avg_write_down_and_exact_reversal(self):
        self._receive(self.avg, 10, 50)
        self._receive(self.avg, 10, 70)  # متوسط 60
        assessment = post_nrv_assessment(self._assessment(self.avg, 45), created_by=self.user)
        self.assertEqual(assessment.adjustment_amount, Decimal("300.00"))
        stock = Stock.objects.get(branch=self.branch, product=self.avg)
        self.assertEqual(stock.average_cost, Decimal("45.0000"))
        reverse_nrv_assessment(assessment, created_by=self.user)
        stock.refresh_from_db()
        self.assertEqual(stock.average_cost, Decimal("60.0000"))
        self.assertEqual(stock_value(self.company, self.branch, self.avg), Decimal("1200.00"))
        assessment.refresh_from_db()
        self.assertEqual(assessment.status, InventoryValuationAssessment.Status.REVERSED)
        self.assertIsNotNone(assessment.reversal_journal_entry_id)

    def test_fifo_reversal_restores_layers_exactly(self):
        self._receive(self.fifo, 10, 50)
        self._receive(self.fifo, 10, 70)
        assessment = post_nrv_assessment(self._assessment(self.fifo, 60), created_by=self.user)
        reverse_nrv_assessment(assessment, created_by=self.user)
        costs = list(
            StockCostLayer.objects.filter(product=self.fifo, quantity__gt=0)
            .order_by("id")
            .values_list("quantity", "unit_cost")
        )
        self.assertEqual(costs, [(Decimal("10.000"), Decimal("50.0000")), (Decimal("10.000"), Decimal("70.0000"))])

    def test_reversal_refused_after_partial_sale(self):
        self._receive(self.fifo, 10, 70)
        assessment = post_nrv_assessment(self._assessment(self.fifo, 60), created_by=self.user)
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.fifo,
            quantity=Decimal("4"),
            source_type="test",
            source_id="nrv-sell2",
        )
        with self.assertRaises(ValueError):
            reverse_nrv_assessment(assessment, created_by=self.user)

    def test_no_stock_refused(self):
        with self.assertRaises(ValueError):
            post_nrv_assessment(self._assessment(self.fifo, 10), created_by=self.user)

    def test_nrv_not_below_cost_refused(self):
        self._receive(self.fifo, 10, 50)
        with self.assertRaises(ValueError):
            post_nrv_assessment(self._assessment(self.fifo, 60), created_by=self.user)

    def test_std_refused(self):
        std = Product.objects.create(
            company=self.company,
            name="صنف STD",
            sku="NRV-S",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="STD",
            standard_cost=Decimal("55"),
        )
        self._receive(std, 10, 55)
        with self.assertRaises(ValueError):
            post_nrv_assessment(self._assessment(std, 40), created_by=self.user)

    def test_api_create_post_reverse(self):
        self._receive(self.fifo, 10, 70)
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(
            "/api/retail/nrv-assessments/",
            {
                "branch": self.branch.pk,
                "product": self.fifo.pk,
                "assessment_date": str(self.today),
                "nrv_per_unit": "60",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        aid = resp.data["id"]
        resp = client.post(f"/api/retail/nrv-assessments/{aid}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["adjustment_amount"]), Decimal("100.00"))
        resp = client.post(f"/api/retail/nrv-assessments/{aid}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")


class TwoStepTransferTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ", is_main=False)
        cls.today = datetime.date.today()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف تحويل",
            sku="TR-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("20"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="tr-open",
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.branch2.refresh_from_db()

    def _transfer(self, qty="10", product=None, **line_kwargs):
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            number=f"TRF-T-{StockTransfer.objects.count() + 1}",
            transfer_date=self.today,
        )
        line = StockTransferLine.objects.create(
            transfer=transfer,
            product=product or self.product,
            quantity=Decimal(str(qty)),
            **line_kwargs,
        )
        return transfer, line

    def _stock_qty(self, branch, product=None):
        rows = Stock.objects.filter(branch=branch, product=product or self.product)
        return sum((r.quantity for r in rows), Decimal("0"))

    def test_ship_to_transit_visible_then_full_receipt(self):
        transfer, line = self._transfer(10)
        ship_stock_transfer(transfer, created_by=self.user)
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.IN_TRANSIT)
        self.assertTrue(transfer.transit_warehouse.is_transit)
        # المصدر نقص، والوجهة ترى الكمية في المخزن العابر فقط.
        self.assertEqual(self._stock_qty(self.branch), Decimal("10"))
        transit_stock = Stock.objects.get(branch=self.branch2, warehouse=transfer.transit_warehouse)
        self.assertEqual(transit_stock.quantity, Decimal("10"))
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.get(f"/api/retail/stock/?company={self.company.pk}&branch={self.branch2.pk}&in_transit=1")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = [r for r in resp.data["results"] if r["product"] == self.product.pk]
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["in_transit"])
        # استلام كامل.
        receipt = receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": line.pk, "quantity_received": "10"}],
            receipt_date=self.today,
            received_by=self.user,
            received_by_name="أمين المخزن",
            created_by=self.user,
        )
        transfer.refresh_from_db()
        line.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.RECEIVED)
        self.assertFalse(transfer.has_discrepancy)
        self.assertEqual(line.received_quantity, Decimal("10"))
        transit_stock.refresh_from_db()
        self.assertEqual(transit_stock.quantity, Decimal("0"))
        self.assertEqual(self._stock_qty(self.branch2), Decimal("10"))
        self.assertEqual(receipt.lines.get().shortage_quantity, Decimal("0"))

    def test_partial_receipt_then_close_with_discrepancy_not_absorbed(self):
        transfer, line = self._transfer(10)
        ship_stock_transfer(transfer, created_by=self.user)
        receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": line.pk, "quantity_received": "6"}],
            receipt_date=self.today,
            created_by=self.user,
        )
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.PARTIALLY_RECEIVED)
        self.assertFalse(transfer.has_discrepancy)
        # إغلاق باستلام 2 أخرى: نقص 2 مُسجَّل ومُعلَّم وباقٍ في العابر.
        receipt = receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": line.pk, "quantity_received": "2"}],
            receipt_date=self.today,
            close_transfer=True,
            created_by=self.user,
        )
        transfer.refresh_from_db()
        line.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.RECEIVED_WITH_DISCREPANCY)
        self.assertTrue(transfer.has_discrepancy)
        self.assertEqual(line.in_transit_quantity, Decimal("2"))
        self.assertEqual(receipt.lines.get().shortage_quantity, Decimal("2"))
        transit_stock = Stock.objects.get(branch=self.branch2, warehouse=transfer.transit_warehouse)
        self.assertEqual(transit_stock.quantity, Decimal("2"))
        # وصول النقص لاحقًا: استلامه يزيل الفرق.
        receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": line.pk, "quantity_received": "2"}],
            receipt_date=self.today,
            created_by=self.user,
        )
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.RECEIVED)
        self.assertFalse(transfer.has_discrepancy)

    def test_over_receipt_refused(self):
        transfer, line = self._transfer(10)
        ship_stock_transfer(transfer, created_by=self.user)
        with self.assertRaises(ValueError):
            receive_stock_transfer(
                transfer,
                lines_data=[{"transfer_line": line.pk, "quantity_received": "11"}],
                receipt_date=self.today,
                created_by=self.user,
            )

    def test_one_step_post_still_works(self):
        transfer, line = self._transfer(5)
        post_stock_transfer(transfer, created_by=self.user)
        transfer.refresh_from_db()
        line.refresh_from_db()
        self.assertEqual(transfer.status, StockTransfer.Status.POSTED)
        self.assertEqual(line.shipped_quantity, Decimal("5"))
        self.assertEqual(line.received_quantity, Decimal("5"))
        self.assertEqual(self._stock_qty(self.branch2), Decimal("5"))

    def test_batch_moves_only_on_receipt(self):
        product = Product.objects.create(
            company=self.company,
            name="صنف تشغيلة",
            sku="TR-B",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.BATCH,
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="tr-batch",
        )
        ProductBatch.objects.create(
            company=self.company,
            branch=self.branch,
            product=product,
            batch_number="B1",
            quantity=Decimal("10"),
        )
        transfer, line = self._transfer(10, product=product)
        ship_stock_transfer(transfer, created_by=self.user)
        self.assertEqual(ProductBatch.objects.get(branch=self.branch, product=product).quantity, Decimal("0"))
        self.assertFalse(ProductBatch.objects.filter(branch=self.branch2, product=product).exists())
        receive_stock_transfer(
            transfer,
            lines_data=[{"transfer_line": line.pk, "quantity_received": "7"}],
            receipt_date=self.today,
            created_by=self.user,
        )
        self.assertEqual(
            ProductBatch.objects.get(branch=self.branch2, product=product, batch_number="B1").quantity,
            Decimal("7"),
        )

    def test_serial_in_transit_until_receipt(self):
        product = Product.objects.create(
            company=self.company,
            name="صنف سيريال",
            sku="TR-S",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.SERIAL,
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("3"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="tr-serial",
        )
        for number in ("S1", "S2", "S3"):
            ProductSerial.objects.create(
                company=self.company,
                branch=self.branch,
                product=product,
                serial_number=number,
                status=ProductSerial.Status.AVAILABLE,
            )
        transfer, line = self._transfer(3, product=product, serial_numbers=["S1", "S2", "S3"])
        ship_stock_transfer(transfer, created_by=self.user)
        self.assertEqual(
            set(ProductSerial.objects.filter(product=product).values_list("status", flat=True)),
            {ProductSerial.Status.IN_TRANSIT},
        )
        receive_stock_transfer(
            transfer,
            lines_data=[
                {
                    "transfer_line": line.pk,
                    "quantity_received": "2",
                    "serial_numbers": ["S1", "S3"],
                }
            ],
            receipt_date=self.today,
            created_by=self.user,
        )
        received = ProductSerial.objects.filter(
            product=product, status=ProductSerial.Status.AVAILABLE, branch=self.branch2
        )
        self.assertEqual({r.serial_number for r in received}, {"S1", "S3"})
        self.assertEqual(ProductSerial.objects.get(serial_number="S2").status, ProductSerial.Status.IN_TRANSIT)

    def test_api_ship_and_receive(self):
        transfer, line = self._transfer(4)
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(f"/api/retail/transfers/{transfer.pk}/ship/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "IN_TRANSIT")
        resp = client.post(
            f"/api/retail/transfers/{transfer.pk}/receive/",
            {"lines": [{"transfer_line": line.pk, "quantity_received": "4"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "RECEIVED")
        self.assertIn("receipt", resp.data)
