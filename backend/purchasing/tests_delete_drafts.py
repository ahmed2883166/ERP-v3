"""حذف المسودات: فاتورة شراء ودفعة مورّد — المسودة تُحذف، والمرحّل يُعكس.

الوكيل الذي أنهى دورة كاملة علق عند إقفال السنة: مسودة فاتورة شراء بلا
حذف من الشاشة. الخادم كان يدعم حذف مسودة الفاتورة، والشاشة لم تعرض الزر.
هنا يُثبَّت العقد في الخادم: DELETE على مسودة ينجح، وعلى مرحّل يُرفض.
"""

import datetime
from decimal import Decimal

from purchasing.models import PurchaseInvoice, SupplierPayment
from purchasing.tests import make_company

from accounting.services import get_account
from django.test import TestCase
from rest_framework.test import APIClient
from partners.services import create_supplier_with_opening
from retail.models import Product
from treasury.models import TreasuryAccount


class DeleteDraftDocumentsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورد", opening_balance=0)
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
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.cash.refresh_from_db()
        self.supplier.refresh_from_db()

    def _draft_invoice(self):
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_delete_draft_purchase_invoice(self):
        invoice = self._draft_invoice()
        resp = self.client.delete(f"/api/purchasing/invoices/{invoice['id']}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(PurchaseInvoice.objects.filter(pk=invoice["id"]).exists())

    def test_delete_posted_purchase_invoice_refused(self):
        invoice = self._draft_invoice()
        self.assertEqual(self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/").status_code, 200)
        resp = self.client.delete(f"/api/purchasing/invoices/{invoice['id']}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(PurchaseInvoice.objects.filter(pk=invoice["id"]).exists())

    def test_delete_draft_supplier_payment(self):
        payment = SupplierPayment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            amount=Decimal("100"),
            payment_date=datetime.date.today(),
            status=SupplierPayment.Status.DRAFT,
        )
        resp = self.client.delete(f"/api/purchasing/payments/{payment.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(SupplierPayment.objects.filter(pk=payment.pk).exists())

    def test_delete_posted_supplier_payment_refused(self):
        payment = SupplierPayment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            amount=Decimal("100"),
            payment_date=datetime.date.today(),
            status=SupplierPayment.Status.POSTED,
        )
        resp = self.client.delete(f"/api/purchasing/payments/{payment.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(SupplierPayment.objects.filter(pk=payment.pk).exists())
