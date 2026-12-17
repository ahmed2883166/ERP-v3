"""fixes24 G3: مخزن افتراضي، بنود جرد، فاتورة شراء بعد استلام كامل،
مستودع إذن التسليم، ربط فاتورة البيع بأمر البيع."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import GoodsReceiptNote, PurchaseInvoice, PurchaseOrder
from purchasing.services import post_goods_receipt, post_purchase_invoice
from retail.models import Product, SalesInvoice, SalesOrder, Stock, StockCountSession
from retail.tests import make_approver, make_company, submit_and_approve_invoice
from treasury.models import TreasuryAccount
from warehouses.models import Warehouse


class Fixes24G3Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="G3-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def _order(self, qty="10"):
        resp = self.client.post(
            "/api/retail/quotations/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "quotation_date": self.today,
                "valid_until": self.today,
                "lines": [{"product": self.product.pk, "quantity": qty, "unit_price": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        qid = resp.data["id"]
        self.client.post(f"/api/retail/quotations/{qid}/accept/")
        resp = self.client.post(f"/api/retail/quotations/{qid}/convert_to_order/")
        self.assertEqual(resp.status_code, 201, resp.content)
        return SalesOrder.objects.get(pk=resp.data["id"])

    def _invoice_post(self, body):
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        inv_id = resp.data["id"]
        submit_and_approve_invoice(self.client, inv_id, self.approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{inv_id}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return SalesInvoice.objects.get(pk=inv_id)

    def test_first_warehouse_becomes_default_and_invoice_posts(self):
        resp = self.client.post(
            "/api/warehouses/warehouses/",
            {"branch": self.branch.pk, "code": "WH1", "name": "مخزن وحيد"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        warehouse = Warehouse.objects.get(pk=resp.data["id"])
        self.assertTrue(warehouse.is_default)
        Stock.objects.create(
            company=self.company, branch=self.branch, warehouse=warehouse, product=self.product, quantity=Decimal("10")
        )
        self._invoice_post(
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_price": "100", "tax_rate": "0"}],
            }
        )
        self.assertEqual(Stock.objects.get(warehouse=warehouse, product=self.product).quantity, Decimal("8"))

    def test_single_non_default_warehouse_resolves(self):
        warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="WHX", name="غير افتراضي", is_default=False
        )
        Stock.objects.create(
            company=self.company, branch=self.branch, warehouse=warehouse, product=self.product, quantity=Decimal("10")
        )
        self._invoice_post(
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_price": "100", "tax_rate": "0"}],
            }
        )
        self.assertEqual(Stock.objects.get(warehouse=warehouse, product=self.product).quantity, Decimal("8"))

    def test_count_session_lines_saved_and_completable(self):
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("10"))
        resp = self.client.post(
            "/api/retail/stock-counts/",
            {
                "branch": self.branch.pk,
                "count_date": self.today,
                "lines": [{"product": self.product.pk, "counted_quantity": "9"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(len(resp.data["lines"]), 1)
        session_id = resp.data["id"]
        resp = self.client.post(f"/api/retail/stock-counts/{session_id}/start/")
        self.assertEqual(resp.status_code, 200, resp.content)
        line_id = resp.data["lines"][0]["id"]
        resp = self.client.post(
            f"/api/retail/stock-counts/{session_id}/submit-count/",
            {"counts": [{"line_id": line_id, "counted_quantity": "9"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(StockCountSession.objects.get(pk=session_id).status, StockCountSession.Status.REVIEW)

    def test_count_session_add_line_after_create(self):
        resp = self.client.post(
            "/api/retail/stock-counts/", {"branch": self.branch.pk, "count_date": self.today}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        session_id = resp.data["id"]
        resp = self.client.post(
            f"/api/retail/stock-counts/{session_id}/lines/", {"product": self.product.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(len(resp.data["lines"]), 1)

    def test_purchase_invoice_after_full_receipt_without_grn_link(self):
        resp = self.client.post(
            "/api/purchasing/orders/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "order_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "10", "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order_id = resp.data["id"]
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/purchasing/orders/{order_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        order = PurchaseOrder.objects.get(pk=order_id)
        resp = self.client.post(
            "/api/purchasing/goods-receipts/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "purchase_order": order.pk,
                "receipt_date": self.today,
                "received_by_name": "أمين",
                "lines": [{"purchase_order_line": order.lines.get().pk, "received_quantity": "10"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        grn = GoodsReceiptNote.objects.get(pk=resp.data["id"])
        post_goods_receipt(grn, user=self.user)
        order.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.RECEIVED)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number="PI-G3-1",
            invoice_date=datetime.date.today(),
        )
        invoice.lines.create(
            product=self.product,
            purchase_order_line=order.lines.get(),
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, PurchaseInvoice.Status.POSTED)
        self.assertEqual(invoice.goods_receipt_id, grn.pk)
        total_stock = sum(
            (r.quantity for r in Stock.objects.filter(branch=self.branch, product=self.product)), Decimal("0")
        )
        self.assertEqual(total_stock, Decimal("10"))

    def test_delivery_note_warehouse_and_invoice_sales_order_no_double_deduction(self):
        warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="WH-T", name="مستودع تسليم", is_default=False
        )
        Stock.objects.create(
            company=self.company, branch=self.branch, warehouse=warehouse, product=self.product, quantity=Decimal("10")
        )
        order = self._order(qty="10")
        line = order.lines.first()
        resp = self.client.post(
            "/api/retail/delivery-notes/",
            {
                "branch": self.branch.pk,
                "sales_order": order.pk,
                "warehouse": warehouse.pk,
                "delivery_date": self.today,
                "lines": [{"order_line": line.pk, "product": self.product.pk, "quantity": "10"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["warehouse"], warehouse.pk)
        resp = self.client.post(f"/api/retail/delivery-notes/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Stock.objects.get(warehouse=warehouse, product=self.product).quantity, Decimal("0"))
        invoice = self._invoice_post(
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "sales_order": order.pk,
                "payment_method": "CREDIT",
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "10", "unit_price": "100", "tax_rate": "0"}],
            }
        )
        self.assertEqual(invoice.sales_order_id, order.pk)
        self.assertEqual(Stock.objects.get(warehouse=warehouse, product=self.product).quantity, Decimal("0"))
