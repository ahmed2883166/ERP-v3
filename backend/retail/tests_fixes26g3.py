"""fixes26 G3: أقفال الرأس وذرية الاستبدال.

قيد فريد (invoice, product) غير آمن: نفس المنتج بتشغيلتين مختلفتين
بندان مشروعان في فاتورة واحدة (الواجهة تسمح بصف لكل تشغيلة)، فالحماية
هي قفل الرأس عند التحديث لا القيد.
"""

import datetime
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import GoodsReceiptLine, GoodsReceiptNote
from purchasing.tests import make_approver, make_company
from retail.models import Product, ProductBatch, SalesInvoice, SalesOrder
from retail.services import _refresh_order_status


class Fixes26G3Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="F26G3-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        cls.today = str(timezone.localdate())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.customer.refresh_from_db()
        self.product.refresh_from_db()

    def _invoice(self, lines):
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": self.today,
                "lines": lines,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_same_product_two_batches_allowed_and_update_replaces_not_doubles(self):
        batch_a = ProductBatch.objects.create(
            company=self.company, branch=self.branch, product=self.product, batch_number="A", quantity=Decimal("10")
        )
        batch_b = ProductBatch.objects.create(
            company=self.company, branch=self.branch, product=self.product, batch_number="B", quantity=Decimal("10")
        )
        lines = [
            {"product": self.product.pk, "quantity": "2", "unit_price": "100", "tax_rate": "0", "batch": batch_a.pk},
            {"product": self.product.pk, "quantity": "3", "unit_price": "100", "tax_rate": "0", "batch": batch_b.pk},
        ]
        invoice_id = self._invoice(lines)
        self.assertEqual(SalesInvoice.objects.get(pk=invoice_id).lines.count(), 2)
        # تحديثان متتاليان بنفس البنود: الاستبدال تحت قفل الرأس
        # يبقي بندين لا أربعة.
        for _ in range(2):
            resp = self.client.patch(f"/api/retail/invoices/{invoice_id}/", {"lines": lines}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        self.assertEqual(invoice.lines.count(), 2)
        self.assertEqual(invoice.total, Decimal("500.00"))

    def test_grn_update_failure_rolls_back_head_and_lines(self):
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
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.user)
        from purchasing.models import PurchaseOrder

        order = PurchaseOrder.objects.get(pk=order_id)
        resp = self.client.post(
            "/api/purchasing/goods-receipts/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "purchase_order": order.pk,
                "receipt_date": self.today,
                "received_by_name": "أمين",
                "notes": "أصلي",
                "lines": [{"purchase_order_line": order.lines.get().pk, "received_quantity": "10"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        grn_id = resp.data["id"]
        with patch.object(GoodsReceiptLine, "save", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.client.patch(
                    f"/api/purchasing/goods-receipts/{grn_id}/",
                    {
                        "notes": "معدّل",
                        "lines": [{"purchase_order_line": order.lines.get().pk, "received_quantity": "4"}],
                    },
                    format="json",
                )
        grn = GoodsReceiptNote.objects.get(pk=grn_id)
        self.assertEqual(grn.notes, "أصلي")
        self.assertEqual([str(line.received_quantity) for line in grn.lines.all()], ["10.000"])

    def test_sales_order_status_refresh_reads_locked_fresh_order(self):
        order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SO-F26G3",
            order_date=datetime.date.today(),
            status=SalesOrder.Status.CONFIRMED,
        )
        order.lines.create(
            product=self.product, quantity=Decimal("5"), invoiced_quantity=Decimal("5"), unit_price=Decimal("100")
        )
        stale = SalesOrder.objects.get(pk=order.pk)
        stale.status = SalesOrder.Status.CONFIRMED
        _refresh_order_status(stale)
        order.refresh_from_db()
        self.assertEqual(order.status, SalesOrder.Status.INVOICED)
