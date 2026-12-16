"""دفتر حركة المخزون بتاريخ المستند: الظهور في الفترة الصحيحة وتاريخ السطر."""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from purchasing.models import GoodsReceiptLine, GoodsReceiptNote, PurchaseOrder, PurchaseOrderLine
from purchasing.services import post_goods_receipt
from reports.services import stock_ledger
from reports.tests_stock_ledger import make_company
from retail.models import Product, StockMovement


class StockLedgerDocumentDateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = timezone.localdate()
        create_fiscal_year(self.company, self.today.year)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company, name="أسمنت", sku="CEM-L", purchase_price=Decimal("100"), cost_method="FIFO"
        )

    def _receive_via_grn(self, suffix, receipt_date, unit_cost, quantity="10"):
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PO-{suffix}",
            order_date=receipt_date,
            status=PurchaseOrder.Status.APPROVED,
        )
        pol = PurchaseOrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number=f"GRN-{suffix}",
            receipt_date=receipt_date,
        )
        GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=self.product,
            received_quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
        )
        post_goods_receipt(grn, user=self.user)
        return grn

    def test_backdated_receipt_shows_in_its_own_period(self):
        old_date = self.today - datetime.timedelta(days=10)
        self._receive_via_grn("A", old_date, "100")

        ledger = stock_ledger(self.company, date_from=old_date, date_to=old_date)

        self.assertEqual(ledger["count"], 1)
        self.assertEqual(ledger["rows"][0]["date"], str(old_date))
        self.assertEqual(ledger["rows"][0]["balance_after"], "10.000")

    def test_backdated_receipt_not_in_posting_day_period(self):
        old_date = self.today - datetime.timedelta(days=10)
        self._receive_via_grn("A", old_date, "100")

        ledger = stock_ledger(self.company, date_from=self.today, date_to=self.today)

        self.assertEqual(ledger["count"], 0)

    def test_ledger_orders_by_document_date_not_posting_order(self):
        old_date = self.today - datetime.timedelta(days=10)
        self._receive_via_grn("B", self.today, "200")
        self._receive_via_grn("A", old_date, "100")

        ledger = stock_ledger(self.company)

        self.assertEqual([row["date"] for row in ledger["rows"]], [str(old_date), str(self.today)])
        # الرصيد الجاري يتبع ترتيب تاريخ المستند: 10 ثم 20.
        self.assertEqual([row["balance_after"] for row in ledger["rows"]], ["10.000", "20.000"])

    def test_movement_without_document_date_uses_posting_date(self):
        StockMovement.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            kind=StockMovement.Kind.ADJUSTMENT_GAIN,
            quantity=Decimal("7"),
            unit_cost=Decimal("10"),
        )

        ledger = stock_ledger(self.company, date_from=self.today, date_to=self.today)

        self.assertEqual(ledger["count"], 1)
        self.assertEqual(ledger["rows"][0]["date"], str(self.today))
