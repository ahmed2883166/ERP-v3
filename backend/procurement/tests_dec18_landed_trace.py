"""M-083 — دليل كمية الاستلام: مُثبت للبيع وحده، ومرفوض عند أي حركة غامضة."""

from decimal import Decimal

from django.test import TestCase

from partners.models import Supplier
from purchasing.models import (
    GoodsReceiptLine,
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
)
from retail.costing import consume_stock, receive_stock, transfer_stock
from retail.models import Product, StockMovement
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
        if self.warehouse is None:
            self.warehouse = Warehouse.objects.create(
                company=self.company, branch=self.branch, code="TRC-1", name="مخزن الدليل", is_default=True
            )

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

    def _goods_receipt_note(self):
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            order_date="2026-12-18",
            status=PurchaseOrder.Status.APPROVED,
        )
        self._po_line = PurchaseOrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
        )
        return GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            receipt_date="2026-12-18",
            status=GoodsReceiptNote.Status.POSTED,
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

    def test_receipt_after_the_sale_is_still_proven(self):
        self._receive()
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("3"),
            warehouse=self.warehouse,
            created_by=self.user,
        )
        later = PurchaseInvoiceLine.objects.create(
            invoice=self.invoice, product=self.product, quantity=Decimal("5"), unit_cost=Decimal("100")
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("100"),
            source_type="purchase_invoice_line",
            source_id=str(later.pk),
            warehouse=self.warehouse,
            created_by=self.user,
        )
        evidence = resolve_receipt_evidence(self.company, self.branch, self.line)
        self.assertEqual(evidence["code"], "PROVEN")
        self.assertEqual((evidence["proven_sold"], evidence["proven_on_hand"]), (Decimal("3"), Decimal("7")))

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
        grn = self._goods_receipt_note()
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=self._po_line,
            product=self.product,
            received_quantity=Decimal("10"),
            unit_cost=Decimal("100"),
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


class LotEvidenceLedgerTests(LandedTraceEvidenceTests):
    """التقاط الدليل كتابةً: الاستلام يفتح أصلًا، والبيع يُنسب، والتحويل يُلغي الإثبات."""

    def _receive(self):
        LandedTraceEvidenceTests._receive(self)

    def test_receipt_opens_an_exact_origin(self):
        from procurement.models import StockLotEvidence

        self._receive()
        row = StockLotEvidence.objects.get(product=self.product, kind=StockLotEvidence.Kind.RECEIPT)
        self.assertEqual(row.quantity, Decimal("10"))
        self.assertEqual(row.origin_key, f"purchase_invoice_line:{self.line.pk}")

    def test_sale_is_attributed_to_the_single_origin(self):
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
        self.assertEqual(
            (evidence["code"], evidence["proven_sold"], evidence["proven_on_hand"]),
            ("PROVEN", Decimal("4"), Decimal("6")),
        )

    def test_transfer_poisons_the_origin_and_the_resolver_says_why(self):
        from procurement.models import StockLotEvidence

        self._receive()
        other = Warehouse.objects.create(company=self.company, branch=self.branch, code="TRC-3", name="مخزن ثالث")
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
        self.assertTrue(
            StockLotEvidence.objects.filter(product=self.product, kind=StockLotEvidence.Kind.UNPROVEN).exists()
        )
        evidence = resolve_receipt_evidence(self.company, self.branch, self.line)
        self.assertEqual(evidence["code"], "AMBIGUOUS_HISTORY")
        self.assertEqual(evidence["proven_on_hand"], Decimal("0"))
        self.assertIn("إثبات", evidence["unknown_reason"])

    def test_second_receipt_in_same_warehouse_makes_a_sale_ambiguous(self):
        from procurement.models import StockLotEvidence

        self._receive()
        other_line = PurchaseInvoiceLine.objects.create(
            invoice=self.invoice, product=self.product, quantity=Decimal("5"), unit_cost=Decimal("100")
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("100"),
            source_type="purchase_invoice_line",
            source_id=str(other_line.pk),
            warehouse=self.warehouse,
            created_by=self.user,
        )
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("3"),
            warehouse=self.warehouse,
            created_by=self.user,
        )
        self.assertTrue(
            StockLotEvidence.objects.filter(product=self.product, kind=StockLotEvidence.Kind.AMBIGUOUS_SALE).exists()
        )
        evidence = resolve_receipt_evidence(self.company, self.branch, self.line)
        self.assertEqual(evidence["code"], "AMBIGUOUS_HISTORY")
        self.assertIn("أكثر من استلام", evidence["unknown_reason"])

    def test_overlapping_claim_wins_even_when_the_ledger_exists(self):
        grn = self._goods_receipt_note()
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=self._po_line,
            product=self.product,
            received_quantity=Decimal("10"),
            unit_cost=Decimal("100"),
        )
        self.line.goods_receipt_line = grl
        self.line.save(update_fields=["goods_receipt_line"])
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            source_type="goods_receipt_line",
            source_id=str(grl.pk),
            warehouse=self.warehouse,
            created_by=self.user,
        )
        self.assertTrue(resolve_receipt_evidence(self.company, self.branch, self.line)["code"] == "PROVEN")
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

    def test_ambiguous_sale_before_the_receipt_does_not_poison_the_new_slice(self):
        from procurement.models import StockLotEvidence

        self._receive()
        # بيع غامض سابق على نفس المخزن: بلا أصل مثبت في ذلك الوقت.
        older = StockMovement.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=self.product,
            kind=StockMovement.Kind.SALE,
            quantity=Decimal("-1"),
            unit_cost=Decimal("100"),
            movement_date="2026-12-01",
        )
        StockLotEvidence.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=self.product,
            movement=older,
            kind=StockLotEvidence.Kind.AMBIGUOUS_SALE,
            quantity=Decimal("-1"),
            reason="بيع قديم بلا أصل",
        )
        evidence = resolve_receipt_evidence(self.company, self.branch, self.line)
        self.assertEqual((evidence["code"], evidence["proven_on_hand"]), ("PROVEN", Decimal("10")))

    def test_movement_before_the_receipt_does_not_make_the_slice_unknown(self):
        other = Warehouse.objects.create(company=self.company, branch=self.branch, code="TRC-4", name="مخزن رابع")
        StockMovement.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=self.product,
            kind=StockMovement.Kind.OPENING,
            quantity=Decimal("7"),
            unit_cost=Decimal("90"),
            movement_date="2026-11-01",
        )
        self._receive()
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("3"),
            warehouse=self.warehouse,
            created_by=self.user,
        )
        evidence = resolve_receipt_evidence(self.company, self.branch, self.line)
        self.assertEqual(evidence["code"], "PROVEN")
        self.assertEqual((evidence["proven_sold"], evidence["proven_on_hand"]), (Decimal("3"), Decimal("7")))
        self.assertTrue(other.pk)

    def test_negative_warehouse_balance_is_an_explicit_refusal(self):
        from retail.models import Stock

        self._receive()
        Stock.objects.filter(company=self.company, product=self.product).update(quantity=Decimal("-1"))
        with self.assertRaises(TraceRefusal) as raised:
            resolve_receipt_evidence(self.company, self.branch, self.line)
        self.assertEqual(raised.exception.code, "OVER_CONSUMED")
