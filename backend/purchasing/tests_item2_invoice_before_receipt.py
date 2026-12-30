"""بند ٢ من ورقة القرار: فاتورة مورد قبل الاستلام بترحّل مخزونًا بلا GRNI."""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.models import Supplier
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseOrder, PurchaseOrderLine
from purchasing.services import post_purchase_invoice
from reports.tests_ap_aging import make_company
from retail.models import Product


class InvoiceBeforeReceiptTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.supplier = Supplier.objects.create(company=self.company, name="مورد")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="IT2-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="AVG",
            tracking_mode="NONE",
        )
        self.order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PO-IT2",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        self.pol = PurchaseOrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )

    def _balances(self):
        from accounting.services import trial_balance

        rows = trial_balance(self.company, date_to=self.today)["rows"]
        return {row["code"]: str(row["closing_balance"]) for row in rows if row["code"] in ("1200", "2000", "2020")}

    def test_invoice_on_unreceived_order(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=self.order,
            number="INV-IT2",
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            purchase_order_line=self.pol,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        from retail.models import Stock

        qty = sum(
            (row.quantity for row in Stock.objects.filter(company=self.company, product=self.product)),
            Decimal("0"),
        )
        gl = self._balances()
        # البضاعة لم تُستلم بعد: لا مخزون ولا 1200. الذمة على 2000،
        # ومقابلها مدين 2020 «بضاعة مفوترة لم تُستلم» حتى إذن الاستلام.
        self.assertEqual(qty, Decimal("0"))
        self.assertEqual(gl.get("1200", "0.00"), "0.00")
        self.assertEqual(gl.get("2020", "0.00"), "1000.00")
        self.assertEqual(gl.get("2000", "0.00"), "-1000.00")

    def test_direct_invoice_without_order_still_receives_stock(self):
        """شراء مباشر بلا أمر شراء: الفاتورة هي مستند الاستلام — لا تتغير."""
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="INV-IT2-DIRECT",
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("4"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        from retail.models import Stock

        qty = sum(
            (row.quantity for row in Stock.objects.filter(company=self.company, product=self.product)),
            Decimal("0"),
        )
        self.assertEqual(qty, Decimal("4"))
        self.assertEqual(self._balances().get("1200", "0.00"), "400.00")

    def _invoice(self, unit_cost=Decimal("100"), qty=Decimal("10")):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=self.order,
            number=f"INV-{unit_cost}-{qty}",
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            purchase_order_line=self.pol,
            quantity=qty,
            unit_cost=unit_cost,
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice

    def _receive(self, unit_cost=Decimal("100"), qty=Decimal("10")):
        from purchasing.models import GoodsReceiptLine, GoodsReceiptNote
        from purchasing.services import post_goods_receipt

        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=self.order,
            number="GRN-IT2",
            receipt_date=self.today,
        )
        GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=self.pol,
            product=self.product,
            received_quantity=qty,
            unit_cost=unit_cost,
        )
        post_goods_receipt(grn, user=self.user)
        return grn

    def test_receipt_after_invoice_clears_grni(self):
        self._invoice()
        self.order.refresh_from_db()
        print("PO_STATUS_AFTER_INVOICE", self.order.status)
        self.assertEqual(self._balances().get("2020", "0.00"), "1000.00")
        self._receive()
        gl = self._balances()
        self.assertEqual(gl.get("1200", "0.00"), "1000.00")
        self.assertEqual(gl.get("2020", "0.00"), "0.00")
        self.assertEqual(gl.get("2000", "0.00"), "-1000.00")

    def test_price_difference_between_invoice_and_receipt(self):
        self._invoice(unit_cost=Decimal("110"))
        self._receive(unit_cost=Decimal("100"))
        gl = self._balances()
        self.assertEqual(gl.get("1200", "0.00"), "1000.00")
        self.assertEqual(gl.get("2000", "0.00"), "-1100.00")
        print("RESIDUAL_2020", gl.get("2020", "0.00"))
