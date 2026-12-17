"""بند ٣/٤ من تقرير ١٧ ديسمبر — تعبئة فاتورة الشراء من الأمر.

شاشة فاتورة الشراء كانت تعبّئ البنود بـ«كمية الأمر − المستلم». لبضاعة
استُلمت بإذن استلام ولم تُفوتر بعد يصير المتبقي صفرًا، فلا تُفوتر أبدًا
رغم أن كل كميتها تنتظر الفاتورة (المستلم 10، المفوتر 0). الصحيح هو
المتبقي غير المفوتر: كمية الأمر − المفوتر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_supplier_with_opening
from purchasing.models import GoodsReceiptNote, PurchaseInvoice, PurchaseOrder
from purchasing.services import post_goods_receipt, post_purchase_invoice
from purchasing.tests import make_approver, make_company
from retail.models import Product


class PurchaseOrderLineUninvoicedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد فوترة", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف فوترة",
            sku="INV-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        cls.today = datetime.date.today()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.approver.refresh_from_db()

    def _order(self, qty="10"):
        resp = self.client.post(
            "/api/purchasing/orders/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "order_date": str(self.today),
                "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order_id = resp.data["id"]
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/purchasing/orders/{order_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseOrder.objects.get(pk=order_id)

    def _grn(self, order, qty):
        resp = self.client.post(
            "/api/purchasing/goods-receipts/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "purchase_order": order.pk,
                "receipt_date": str(self.today),
                "received_by_name": "أمين المخزن",
                "lines": [{"purchase_order_line": order.lines.get().pk, "received_quantity": qty}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        grn = GoodsReceiptNote.objects.get(pk=resp.data["id"])
        post_goods_receipt(grn, user=self.user)
        grn.refresh_from_db()
        return grn

    def _order_line_row(self, order):
        resp = self.client.get(f"/api/purchasing/orders/{order.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data["lines"][0]

    def test_received_but_uninvoiced_goods_are_still_invoiceable(self):
        order = self._order("10")
        self._grn(order, "10")
        order.refresh_from_db()
        line = order.lines.get()
        self.assertEqual(line.received_quantity, Decimal("10"))
        # ما كانت الشاشة تحسبه: صفر ⇒ لا بنود تُعبَّأ.
        self.assertEqual(line.quantity - line.received_quantity, Decimal("0"))

        row = self._order_line_row(order)
        self.assertIn("uninvoiced_quantity", row)
        self.assertEqual(Decimal(row["invoiced_quantity"]), Decimal("0.000"))
        self.assertEqual(Decimal(row["uninvoiced_quantity"]), Decimal("10.000"))

    def test_invoicing_the_receipt_reduces_the_uninvoiced_remainder(self):
        order = self._order("10")
        grn = self._grn(order, "4")
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            number="PI-INV-1",
            invoice_date=self.today,
        )
        invoice.lines.create(
            product=self.product,
            purchase_order_line=order.lines.get(),
            goods_receipt_line=grn.lines.get(),
            quantity=Decimal("4"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)

        row = self._order_line_row(order)
        self.assertEqual(Decimal(row["invoiced_quantity"]), Decimal("4.000"))
        self.assertEqual(Decimal(row["uninvoiced_quantity"]), Decimal("6.000"))
