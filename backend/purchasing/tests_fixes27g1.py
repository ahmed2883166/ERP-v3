"""fixes27 G1: قفل رأس فاتورة الشراء ومرتجعها أول التحديث."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework import serializers
from rest_framework.test import APIClient

from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseReturn
from purchasing.serializers import PurchaseInvoiceSerializer, PurchaseReturnSerializer
from purchasing.tests import make_company
from retail.models import Product


class Fixes27G1Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company, name="صنف", sku="G27-1", purchase_price=Decimal("50"), sale_price=Decimal("100")
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_invoice_update_rechecks_locked_status(self):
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
        stale = PurchaseInvoice.objects.get(pk=resp.data["id"])
        PurchaseInvoice.objects.filter(pk=stale.pk).update(status=PurchaseInvoice.Status.POSTED)
        with self.assertRaises(serializers.ValidationError):
            PurchaseInvoiceSerializer().update(stale, {"notes": "تعديل متزامن"})
        stale.refresh_from_db()
        self.assertEqual(stale.status, PurchaseInvoice.Status.POSTED)
        self.assertEqual([str(line.quantity) for line in stale.lines.all()], ["10.000"])

    def test_return_update_rechecks_locked_status(self):
        resp = self.client.post(
            "/api/purchasing/returns/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "return_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        stale = PurchaseReturn.objects.get(pk=resp.data["id"])
        PurchaseReturn.objects.filter(pk=stale.pk).update(status=PurchaseReturn.Status.POSTED)
        with self.assertRaises(serializers.ValidationError):
            PurchaseReturnSerializer().update(stale, {"notes": "تعديل متزامن"})
        stale.refresh_from_db()
        self.assertEqual(stale.status, PurchaseReturn.Status.POSTED)
        self.assertEqual([str(line.quantity) for line in stale.lines.all()], ["2.000"])
