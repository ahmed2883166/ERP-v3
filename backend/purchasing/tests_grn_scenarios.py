"""سيناريوهات إذن الاستلام GRN: استلام جزئي على دفعات، فاتورتان على
إذن واحد، عكس فاتورة ثم إعادة فوترة، عكس إذن بعد بيع جزئي — مع
مطابقة 1200/2020 (و2000) بعد كل حركة."""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import GoodsReceiptNote, PurchaseInvoice, PurchaseOrder
from purchasing.services import (
    post_goods_receipt,
    post_purchase_invoice,
    reverse_goods_receipt,
    reverse_purchase_invoice,
)
from purchasing.tests import make_approver, make_company
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock
from retail.services import post_sales_invoice


class GrnScenarioTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد سيناريو", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف سيناريو",
            sku="SC1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        cls.today = datetime.date.today()
        cls._inv_seq = 0

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    # ------------------------------------------------------------ مساعدات
    def _gl(self, code):
        """رصيد الحساب مدين−دائن من القيود الفعالة."""
        agg = (
            effective_journal_lines(self.company).filter(account__code=code).aggregate(d=Sum("debit"), c=Sum("credit"))
        )
        return (agg["d"] or Decimal("0")) - (agg["c"] or Decimal("0"))

    def _assert_gl(self, inv, grni_credit, payable_credit=Decimal("0")):
        self.assertEqual(self._gl("1200"), Decimal(inv))
        self.assertEqual(self._gl("2020"), -Decimal(grni_credit))
        self.assertEqual(self._gl("2000"), -Decimal(payable_credit))

    def _stock_qty(self):
        rows = Stock.objects.filter(branch=self.branch, product=self.product)
        return sum((r.quantity for r in rows), Decimal("0"))

    def _order(self, qty="10", unit_cost="50"):
        resp = self.client.post(
            "/api/purchasing/orders/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "order_date": str(self.today),
                "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": unit_cost, "tax_rate": "0"}],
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
        return GoodsReceiptNote.objects.get(pk=resp.data["id"])

    def _invoice(self, order, grn, qty, unit_cost="50"):
        self._inv_seq += 1
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            number=f"PI-SC-{self._inv_seq}",
            invoice_date=self.today,
        )
        invoice.lines.create(
            product=self.product,
            purchase_order_line=order.lines.get(),
            goods_receipt_line=grn.lines.get(),
            quantity=Decimal(qty),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        return invoice

    # ------------------------------------------------------------ السيناريوهات
    def test_partial_receipts_in_batches(self):
        order = self._order(qty="10")
        post_goods_receipt(self._grn(order, "4"), user=self.user)
        self.assertEqual(self._stock_qty(), Decimal("4"))
        self._assert_gl("200", "200")
        order.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.PARTIAL)
        self.assertEqual(order.lines.get().received_quantity, Decimal("4"))

        post_goods_receipt(self._grn(order, "6"), user=self.user)
        self.assertEqual(self._stock_qty(), Decimal("10"))
        self._assert_gl("500", "500")
        order.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.RECEIVED)
        self.assertEqual(order.lines.get().received_quantity, Decimal("10"))

        # دفعة ثالثة فوق الكمية مرفوضة ولا تحرك شيئًا.
        with self.assertRaises(ValueError):
            post_goods_receipt(self._grn(order, "1"), user=self.user)
        self._assert_gl("500", "500")

    def test_two_invoices_on_one_grn(self):
        order = self._order(qty="10")
        grn = post_goods_receipt(self._grn(order, "10"), user=self.user)
        self._assert_gl("500", "500")

        post_purchase_invoice(self._invoice(order, grn, "4"), user=self.user)
        self.assertEqual(self._stock_qty(), Decimal("10"))
        self._assert_gl("500", "300", "200")
        grn.lines.get().refresh_from_db()
        self.assertEqual(grn.lines.get().invoiced_quantity, Decimal("4"))

        post_purchase_invoice(self._invoice(order, grn, "6"), user=self.user)
        self._assert_gl("500", "0", "500")
        self.assertEqual(grn.lines.get().invoiced_quantity, Decimal("10"))

        # فاتورة ثالثة فوق المفوتر مرفوضة.
        with self.assertRaises(ValueError):
            post_purchase_invoice(self._invoice(order, grn, "1"), user=self.user)
        self._assert_gl("500", "0", "500")

    def test_reverse_invoice_then_reinvoice(self):
        order = self._order(qty="10")
        grn = post_goods_receipt(self._grn(order, "10"), user=self.user)
        invoice = post_purchase_invoice(self._invoice(order, grn, "10"), user=self.user)
        self._assert_gl("500", "0", "500")

        reverse_purchase_invoice(invoice, user=self.user)
        self.assertEqual(self._stock_qty(), Decimal("10"))
        self._assert_gl("500", "500", "0")
        self.assertEqual(grn.lines.get().invoiced_quantity, Decimal("0"))

        # إعادة فوترة الكمية نفسها بفاتورة جديدة.
        post_purchase_invoice(self._invoice(order, grn, "10"), user=self.user)
        self._assert_gl("500", "0", "500")
        self.assertEqual(grn.lines.get().invoiced_quantity, Decimal("10"))

        # وبعد إعادة الفوترة لا يمكن عكس الإذن.
        with self.assertRaises(ValueError):
            reverse_goods_receipt(grn, user=self.user)
        self._assert_gl("500", "0", "500")

    def test_reverse_grn_after_partial_sale_refused(self):
        order = self._order(qty="10")
        grn = post_goods_receipt(self._grn(order, "10"), user=self.user)
        self._assert_gl("500", "500")

        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        sale = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="S-SC-1",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=sale,
            product=self.product,
            quantity=Decimal("3"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(sale, created_by=self.user)
        self.assertEqual(self._stock_qty(), Decimal("7"))
        # تكلفة البيع 3×50 خرجت من 1200؛ 2020 كما هو.
        self._assert_gl("350", "500")

        # عكس الإذن بعد صرف جزء من طبقته مرفوض ولا يغير شيئًا.
        with self.assertRaises(ValueError):
            reverse_goods_receipt(grn, user=self.user)
        self.assertEqual(self._stock_qty(), Decimal("7"))
        self._assert_gl("350", "500")
        grn.refresh_from_db()
        self.assertEqual(grn.status, GoodsReceiptNote.Status.POSTED)
        order.refresh_from_db()
        self.assertEqual(order.lines.get().received_quantity, Decimal("10"))
