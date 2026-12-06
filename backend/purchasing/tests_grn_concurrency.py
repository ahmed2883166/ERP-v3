"""fixes12-D: قفل إذن الاستلام وبنوده — تزامن وسيناريوهات GRN.

القفل الموحّد (_lock_goods_receipt) في ترحيل الفاتورة المرتبطة
وعكسها وعكس الإذن وترحيله: فاتورتان متزامنتان على بند الإذن
نفسه لا تتجاوزان المستلم، وعكس الإذن لا يتعارض مع فوترته.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase, TransactionTestCase

from accounting.models import JournalLine
from contracting.tests_concurrency import run_concurrent
from partners.services import create_supplier_with_opening
from purchasing.models import (
    GoodsReceiptLine,
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseOrder,
)
from purchasing.services import (
    post_goods_receipt,
    post_purchase_invoice,
    reverse_goods_receipt,
    reverse_purchase_invoice,
)
from purchasing.tests import make_company
from retail.costing import consume_stock
from retail.models import Product, Stock


class GrnScenarioBase:
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد GRN", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف GRN",
            sku="GRN-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        self.today = datetime.date.today()
        self._seq = 0

    def _next(self, prefix):
        self._seq += 1
        return f"{prefix}-{self._seq}"

    def _order(self, qty="10"):
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=self._next("PO"),
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        order.lines.create(product=self.product, quantity=Decimal(qty), unit_cost=Decimal("50"), tax_rate=Decimal("0"))
        return order

    def _grn(self, order, qty, post=True):
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number=self._next("GRN"),
            receipt_date=self.today,
        )
        grn.lines.create(
            purchase_order_line=order.lines.get(),
            product=self.product,
            received_quantity=Decimal(qty),
            unit_cost=Decimal("50"),
        )
        if post:
            post_goods_receipt(grn, user=self.user)
        return grn

    def _invoice(self, order, grn, qty, post=True):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            number=self._next("PI"),
            invoice_date=self.today,
        )
        invoice.lines.create(
            product=self.product,
            purchase_order_line=order.lines.get(),
            goods_receipt_line=grn.lines.get(),
            quantity=Decimal(qty),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        if post:
            post_purchase_invoice(invoice, user=self.user)
        return invoice

    def _gl(self, code):
        agg = JournalLine.objects.filter(entry__company=self.company, account__code=code).aggregate(
            d=Sum("debit"), c=Sum("credit")
        )
        return (agg["d"] or Decimal("0")) - (agg["c"] or Decimal("0"))

    def _assert_1200_2020(self, inv, grni_credit):
        self.assertEqual(self._gl("1200"), Decimal(inv))
        self.assertEqual(self._gl("2020"), -Decimal(grni_credit))

    def _stock_qty(self):
        agg = Stock.objects.filter(branch=self.branch, product=self.product).aggregate(q=Sum("quantity"))
        return agg["q"] or Decimal("0")


class GrnScenarioTests(GrnScenarioBase, TestCase):
    def test_partial_receipts_then_invoices_match_1200_2020_each_step(self):
        order = self._order("10")
        grn1 = self._grn(order, "6")
        self._assert_1200_2020("300", "300")
        grn2 = self._grn(order, "4")
        self._assert_1200_2020("500", "500")
        order.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.RECEIVED)
        self._invoice(order, grn1, "6")
        self._assert_1200_2020("500", "200")
        self._invoice(order, grn2, "4")
        self._assert_1200_2020("500", "0")
        self.assertEqual(self._gl("2000"), Decimal("-500"))
        self.assertEqual(self._stock_qty(), Decimal("10"))

    def test_two_invoices_on_one_grn_then_excess_refused(self):
        order = self._order("10")
        grn = self._grn(order, "10")
        self._assert_1200_2020("500", "500")
        self._invoice(order, grn, "6")
        self._assert_1200_2020("500", "200")
        self._invoice(order, grn, "4")
        self._assert_1200_2020("500", "0")
        grl = grn.lines.get()
        self.assertEqual(grl.invoiced_quantity, Decimal("10"))
        with self.assertRaises(ValueError):
            self._invoice(order, grn, "1")
        self._assert_1200_2020("500", "0")

    def test_reverse_invoice_then_reinvoice_same_quantity(self):
        order = self._order("10")
        grn = self._grn(order, "10")
        invoice = self._invoice(order, grn, "10")
        self._assert_1200_2020("500", "0")
        reverse_purchase_invoice(invoice, user=self.user)
        self._assert_1200_2020("500", "500")
        self.assertEqual(grn.lines.get().invoiced_quantity, Decimal("0"))
        self._invoice(order, grn, "10")
        self._assert_1200_2020("500", "0")
        self.assertEqual(grn.lines.get().invoiced_quantity, Decimal("10"))

    def test_reverse_grn_after_partial_sale_refused_and_balances_hold(self):
        order = self._order("10")
        grn = self._grn(order, "10")
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("4"),
            created_by=self.user,
        )
        self.assertEqual(self._stock_qty(), Decimal("6"))
        # بيع جزء من طبقة الاستلام: عكس الإذن كاملًا يُرفض ولا
        # يترك 1200/2020 أو المخزون في حالة نصف معكوسة.
        with self.assertRaises(ValueError):
            reverse_goods_receipt(grn, user=self.user)
        grn.refresh_from_db()
        self.assertEqual(grn.status, GoodsReceiptNote.Status.POSTED)
        self.assertEqual(self._stock_qty(), Decimal("6"))
        self._assert_1200_2020("500", "500")

    def test_reverse_grn_uninvoiced_restores_1200_2020_zero(self):
        order = self._order("10")
        grn = self._grn(order, "10")
        self._assert_1200_2020("500", "500")
        reverse_goods_receipt(grn, user=self.user)
        self._assert_1200_2020("0", "0")
        self.assertEqual(self._stock_qty(), Decimal("0"))
        order.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.APPROVED)
        self.assertEqual(order.lines.get().received_quantity, Decimal("0"))


class GrnConcurrencyTests(GrnScenarioBase, TransactionTestCase):
    serialized_rollback = True

    def test_concurrent_invoices_on_same_grn_line_do_not_overrun(self):
        order = self._order("10")
        grn = self._grn(order, "10")
        inv_a = self._invoice(order, grn, "7", post=False)
        inv_b = self._invoice(order, grn, "7", post=False)
        invoices = iter([inv_a.pk, inv_b.pk])

        def post_one():
            invoice = PurchaseInvoice.objects.get(pk=next(invoices))
            return post_purchase_invoice(invoice, user=self.user).pk

        results = run_concurrent(post_one)
        self.assertEqual(sorted(kind for kind, _ in results), ["err", "ok"], results)
        grl = GoodsReceiptLine.objects.get(pk=grn.lines.get().pk)
        self.assertEqual(grl.invoiced_quantity, Decimal("7"))
        self._assert_1200_2020("500", "150")

    def test_concurrent_grn_reverse_vs_invoice_post_one_wins(self):
        order = self._order("10")
        grn = self._grn(order, "10")
        invoice = self._invoice(order, grn, "10", post=False)
        actions = iter(["invoice", "reverse"])

        def act():
            if next(actions) == "invoice":
                return post_purchase_invoice(PurchaseInvoice.objects.get(pk=invoice.pk), user=self.user).status
            return reverse_goods_receipt(GoodsReceiptNote.objects.get(pk=grn.pk), user=self.user).status

        results = run_concurrent(act)
        self.assertEqual(sorted(kind for kind, _ in results), ["err", "ok"], results)
        grn.refresh_from_db()
        invoice.refresh_from_db()
        grl = GoodsReceiptLine.objects.get(pk=grn.lines.get().pk)
        if invoice.status == PurchaseInvoice.Status.POSTED:
            # الفوترة سبقت: الإذن مرحّل ومفوتر بالكامل و2020 مقفل.
            self.assertEqual(grn.status, GoodsReceiptNote.Status.POSTED)
            self.assertEqual(grl.invoiced_quantity, Decimal("10"))
            self._assert_1200_2020("500", "0")
        else:
            # العكس سبق: الفاتورة مسودة، المخزون و1200/2020 صفر.
            self.assertEqual(grn.status, GoodsReceiptNote.Status.REVERSED)
            self.assertEqual(grl.invoiced_quantity, Decimal("0"))
            self._assert_1200_2020("0", "0")
            self.assertEqual(self._stock_qty(), Decimal("0"))

    def test_concurrent_grn_posts_do_not_overrun_purchase_order(self):
        order = self._order("10")
        grn_a = self._grn(order, "7", post=False)
        grn_b = self._grn(order, "7", post=False)
        grns = iter([grn_a.pk, grn_b.pk])

        def post_one():
            return post_goods_receipt(GoodsReceiptNote.objects.get(pk=next(grns)), user=self.user).pk

        results = run_concurrent(post_one)
        self.assertEqual(sorted(kind for kind, _ in results), ["err", "ok"], results)
        order.refresh_from_db()
        self.assertEqual(order.lines.get().received_quantity, Decimal("7"))
        self.assertEqual(self._stock_qty(), Decimal("7"))
        self._assert_1200_2020("350", "350")
