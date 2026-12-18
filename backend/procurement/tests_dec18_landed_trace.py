"""M-083 — دليل كمية الاستلام: مُثبت للبيع وحده، ومرفوض عند أي حركة غامضة."""

from decimal import Decimal

from django.test import TestCase

from purchasing.models import GoodsReceiptLine, GoodsReceiptNote, PurchaseInvoice, PurchaseInvoiceLine, Supplier
from retail.costing import consume_stock, receive_stock, transfer_stock
from retail.models import Product
from retail.tests import make_company
from warehouses.models import Warehouse

from .trace import TraceRefusal, resolve_receipt_evidence


class LandedTraceEvidenceTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.supplier = Supplier.objects.create(company=self.company, name="مورد دليل")
        self.invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date="2026-12-18",
            status=PurchaseInvoice.Status.POSTED,
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف دليل",
            sku="TRACE-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
            cost_method="AVG",
        )
        self.line = PurchaseInvoiceLine.objects.create(
            invoice=self.invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
        )
        self.warehouse = Warehouse.objects.filter(company=self.company, branch=self.branch).first()

    def _receive(self, quantity=Decimal("10")):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=quantity,
            unit_cost=Decimal("100"),
            source_type="purchase_invoice_line",
            source_id=str(self.line.pk),
            warehouse=self.warehouse,
            created_by=self.user,
        )

    def test_receipt_without_sales_is_fully_proven(self):
        self._receive()
        evidence = resolve_receipt_evidence(self.company, self.branch, self.line)
        self.assertEqual(evidence["code"], "PROVEN")
        self.assertEqual(evidence["proven_on_hand"], Decimal("10"))
        self.assertEqual(evidence["unknown_quantity"], Decimal("0"))

    def test_sold_quantity_is_proven_outflow(self):
        self._receive()
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("4"),
            warehouse=self.warehouse,
            created_by=self.user,
        )
        evidence = resolve_receipt_evidence(self.company, self.branch, self.line)
        self.assertEqual((evidence["proven_sold"], evidence["proven_on_hand"]), (Decimal("4"), Decimal("6")))

    def test_transfer_makes_the_quantity_unprovable(self):
        self._receive()
        other = Warehouse.objects.create(company=self.company, branch=self.branch, code="TRC-2", name="مخزن آخر")
        transfer_stock(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch,
            product=self.product,
            quantity=Decimal("2"),
            from_warehouse=self.warehouse,
            to_warehouse=other,
            created_by=self.user,
        )
        evidence = resolve_receipt_evidence(self.company, self.branch, self.line)
        self.assertEqual(evidence["code"], "AMBIGUOUS_HISTORY")
        self.assertEqual(evidence["unknown_quantity"], Decimal("10"))
        self.assertIn("تحويل", evidence["unknown_reason"])

    def test_missing_receipt_is_an_explicit_refusal(self):
        with self.assertRaises(TraceRefusal) as raised:
            resolve_receipt_evidence(self.company, self.branch, self.line)
        self.assertEqual(raised.exception.code, "NO_RECEIPT_MOVEMENT")

    def test_two_invoice_lines_claiming_one_receipt_line_are_refused(self):
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            receipt_date="2026-12-18",
            status=GoodsReceiptNote.Status.POSTED,
        )
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn, product=self.product, quantity=Decimal("10"), unit_cost=Decimal("100")
        )
        self.line.goods_receipt_line = grl
        self.line.save(update_fields=["goods_receipt_line"])
        PurchaseInvoiceLine.objects.create(
            invoice=self.invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            goods_receipt_line=grl,
        )
        with self.assertRaises(TraceRefusal) as raised:
            resolve_receipt_evidence(self.company, self.branch, self.line)
        self.assertEqual(raised.exception.code, "OVERLAPPING_CLAIM")
