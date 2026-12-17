"""fixes25 G8: استبدال البنود ذري وقفل رأس الأمر عند تحديث حالته."""

import datetime
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseOrder
from purchasing.services import approve_purchase_order, refresh_order_receipt_status
from purchasing.tests import make_approver, make_company
from retail.models import Product


class Fixes25G8Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company, name="صنف", sku="G8-1", purchase_price=Decimal("50"), sale_price=Decimal("100")
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_failed_line_replacement_keeps_old_lines(self):
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "10", "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        with patch.object(PurchaseInvoiceLine, "save", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.client.patch(
                    f"/api/purchasing/invoices/{invoice_id}/",
                    {"lines": [{"product": self.product.pk, "quantity": "3", "unit_cost": "50", "tax_rate": "0"}]},
                    format="json",
                )
        invoice = PurchaseInvoice.objects.get(pk=invoice_id)
        self.assertEqual([str(line.quantity) for line in invoice.lines.all()], ["10.000"])

    def test_receipt_status_refresh_reads_locked_fresh_order(self):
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
        stale = PurchaseOrder.objects.get(pk=resp.data["id"])
        # الاستلام لا يكون على مسودة؛ الاعتماد أولًا ثم تحديث الحالة
        # من الكمية المستلمة المقفلة.
        approve_purchase_order(stale, user=make_approver(self.company, self.branch))
        line = stale.lines.get()
        line.received_quantity = Decimal("10")
        line.save(update_fields=["received_quantity"])
        refresh_order_receipt_status(stale)
        stale.refresh_from_db()
        self.assertEqual(stale.status, PurchaseOrder.Status.RECEIVED)
