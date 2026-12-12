"""ترقيم فاتورة البيع: المسودة بلا رقم، والرقم عند الترحيل.

- الفاتورة تُنشأ مسودة بلا رقم، وملصق سجل التدقيق يعرض «مسودة #<id>».
- الرقم يُولَّد عند الترحيل من عدّاد الشركة (INV-00001، ثم INV-00002).
- ترحيل فاتورة بتاريخ أقدم من آخر فاتورة مرحّلة مرفوض برسالة تسمّي
  آخر تاريخ مسموح.
- الفاتورة المرحّلة لا تُحذف (الحذف للمسودات وحدها).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from core.numbering import DRAFT_NUMBER_LABEL
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, Stock
from retail.tests import make_approver, make_company, submit_and_approve_invoice
from treasury.models import TreasuryAccount
from accounting.services import get_account


class InvoiceNumberingAtPostingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل ترقيم", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف ترقيم",
            sku="NUM-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("50"),
        )
        self.today = datetime.date.today()

    def _create_invoice(self, invoice_date=None):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": str(invoice_date or self.today),
            "lines": [{"product": self.product.pk, "quantity": "1", "price": "100"}],
        }
        return self.client.post("/api/retail/invoices/", body, format="json")

    def test_draft_invoice_has_no_number(self):
        resp = self._create_invoice()
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.number, "")
        self.assertEqual(resp.data["number"], "")
        submit = self.client.post(f"/api/retail/invoices/{invoice.pk}/submit/", {}, format="json")
        self.assertEqual(submit.status_code, 200, submit.content)
        log = AuditLog.objects.filter(resource_type="sales_invoice", object_id=invoice.pk, action="submit").first()
        self.assertIsNotNone(log)
        self.assertEqual(log.label, DRAFT_NUMBER_LABEL.format(invoice.pk))

    def test_number_is_generated_at_posting(self):
        first = SalesInvoice.objects.get(pk=self._create_invoice().data["id"])
        submit_and_approve_invoice(self.client, first.pk, self.approver)
        self.client.force_authenticate(user=self.user)
        posted = self.client.post(f"/api/retail/invoices/{first.pk}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        first.refresh_from_db()
        self.assertEqual(first.number, "INV-00001")
        # المسودة الثانية تبقى بلا رقم حتى تُرحَّل هي الأخرى.
        second = SalesInvoice.objects.get(pk=self._create_invoice().data["id"])
        self.assertEqual(second.number, "")
        submit_and_approve_invoice(self.client, second.pk, self.approver)
        self.client.force_authenticate(user=self.user)
        self.client.post(f"/api/retail/invoices/{second.pk}/post/", {}, format="json")
        second.refresh_from_db()
        self.assertEqual(second.number, "INV-00002")

    def test_posting_backdated_invoice_is_refused(self):
        first = SalesInvoice.objects.get(pk=self._create_invoice().data["id"])
        submit_and_approve_invoice(self.client, first.pk, self.approver)
        self.client.force_authenticate(user=self.user)
        self.assertEqual(self.client.post(f"/api/retail/invoices/{first.pk}/post/", {}, format="json").status_code, 200)
        earlier = self.today - datetime.timedelta(days=3)
        second = SalesInvoice.objects.get(pk=self._create_invoice(invoice_date=earlier).data["id"])
        submit_and_approve_invoice(self.client, second.pk, self.approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{second.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn(str(self.today), str(resp.data))
        second.refresh_from_db()
        self.assertEqual(second.status, SalesInvoice.Status.APPROVED)

    def test_posted_invoice_cannot_be_deleted(self):
        invoice = SalesInvoice.objects.get(pk=self._create_invoice().data["id"])
        submit_and_approve_invoice(self.client, invoice.pk, self.approver)
        self.client.force_authenticate(user=self.user)
        self.client.post(f"/api/retail/invoices/{invoice.pk}/post/", {}, format="json")
        resp = self.client.delete(f"/api/retail/invoices/{invoice.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(SalesInvoice.objects.filter(pk=invoice.pk).exists())
