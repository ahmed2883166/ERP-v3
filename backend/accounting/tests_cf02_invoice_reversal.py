"""CF-02 على مستوى الواجهة: قيد فاتورة مبيعات لا يُعكس من شاشة القيود.

العكس من اليومية يترك الفاتورة POSTED والضريبة في الإقرار والمخزون كما
هو، فينفصل المستند عن الأستاذ ويستحيل بعدها عكس الفاتورة من مسارها
(قيدها أصبح REVERSED). القرار: مصدر واحد للحقيقة — تُرفض اليومية
وتُوجَّه للفاتورة، وعكس الفاتورة نفسه يعكس القيد والمخزون والضريبة معًا.

على الكود قبل fixes36 (61a4040) يفشل اختبار الفاتورة: العكس يُقبل 200
وتبقى الفاتورة POSTED والضريبة 70.
"""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account
from reports.services import sales_tax
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, Stock
from retail.tests import make_approver, make_company, submit_and_approve_invoice


class Cf02InvoiceReversalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        self.month_start = self.today.replace(day=1)
        last_day = calendar.monthrange(self.today.year, self.today.month)[1]
        self.month_end = self.today.replace(day=last_day)
        self.ar = get_account(self.company, "1100")

    def _post_invoice(self):
        """فاتورة 5 × 100 بضريبة 14% — 570 إجمالًا، مخزون 5 ← 0."""
        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="P1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("14"),
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=product, quantity=Decimal("5"))
        created = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": str(self.today),
                "lines": [{"product": product.pk, "quantity": "5", "price": "100"}],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        invoice_id = created.data["id"]
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        posted = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        return SalesInvoice.objects.get(pk=invoice_id), product

    def _vat_output(self):
        return Decimal(str(sales_tax(self.company, self.month_start, self.month_end)["output"]["net_output_tax"]))

    def _ar_balance(self):
        return sum(
            line.debit - line.credit
            for entry in JournalEntry.objects.filter(company=self.company, status__in=("POSTED", "REVERSED"))
            for line in entry.lines.filter(account=self.ar)
        )

    def test_invoice_journal_reverse_from_journal_screen_refused(self):
        invoice, product = self._post_invoice()
        entry = invoice.journal_entry
        self.assertEqual(self._vat_output(), Decimal("70.00"))

        resp = self.client.post(f"/api/accounting/journals/{entry.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("شاشته", resp.data["detail"])

        # لا تغيّر في المستند ولا الأستاذ ولا الضريبة ولا المخزون.
        invoice.refresh_from_db()
        entry.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        self.assertFalse(JournalEntry.objects.filter(reversal_of=entry).exists())
        self.assertEqual(self._vat_output(), Decimal("70.00"))
        self.assertEqual(self._ar_balance(), Decimal("570.00"))
        self.assertEqual(Stock.objects.get(branch=self.branch, product=product).quantity, Decimal("0"))

        # المسار الصحيح واحد: عكس الفاتورة نفسها يتبعها القيد والمخزون والضريبة.
        resp = self.client.post(
            f"/api/retail/invoices/{invoice.pk}/reverse/", {"reason": "سبب اختباري للعكس"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice.refresh_from_db()
        entry.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.REVERSED)
        self.assertEqual(entry.status, JournalEntry.Status.REVERSED)
        self.assertEqual(self._vat_output(), Decimal("0.00"))
        self.assertEqual(self._ar_balance(), Decimal("0.00"))
        self.assertEqual(Stock.objects.get(branch=self.branch, product=product).quantity, Decimal("5"))
