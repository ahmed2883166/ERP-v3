"""بند 13: عكس فاتورة عليها تحصيل مخصص.

قبل الإصلاح: عكس فاتورة مسددة بإيصال تحصيل مخصص كان ينجح، فيبقى
التخصيص معلّقًا على فاتورة ملغاة وتتحول ذمة العميل في 1100 إلى رصيد
دائن بقيمة التحصيل بلا مستند. الآن يُرفض العكس برسالة عربية، وبعد عكس
الإيصال يمرّ العكس وتعود الذمة إلى الصفر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import Product, ReceiptAllocation, SalesInvoice
from retail.tests import make_approver, make_company
from treasury.models import TreasuryAccount


class ReverseInvoiceWithReceiptTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("1000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="P-13",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        from retail.costing import receive_stock

        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="p13",
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.cash.refresh_from_db()
        self.customer.refresh_from_db()

    def _gl(self, code):
        account = get_account(self.company, code)
        total = Decimal("0")
        for line in account.journal_lines.all():
            total += line.debit - line.credit
        return total

    def _posted_invoice(self):
        from rest_framework.test import APIClient

        from retail.services import post_sales_invoice
        from retail.tests import submit_and_approve_invoice

        client = APIClient()
        client.force_authenticate(user=self.user)
        created = client.post(
            "/api/retail/invoices/",
            {
                "company": self.company.pk,
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(datetime.date.today()),
                "payment_method": "CREDIT",
                "lines": [{"product": self.product.pk, "quantity": 1, "discount_amount": 0}],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        invoice_id = created.data["id"]
        submit_and_approve_invoice(client, invoice_id, make_approver(self.company, self.branch))
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)
        return invoice

    def _receipt(self, invoice, amount):
        from retail.services import create_customer_receipt

        return create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=amount,
            allocations=[{"invoice": invoice.pk, "amount": amount}],
            created_by=self.user,
        )

    def test_reversal_is_refused_while_an_allocated_receipt_exists(self):
        from retail.services import reverse_sales_invoice

        invoice = self._posted_invoice()
        self._receipt(invoice, invoice.total)
        self.assertEqual(self._gl("1100"), Decimal("0.00"))

        with self.assertRaisesMessage(ValueError, "عليها تحصيل مخصص"):
            reverse_sales_invoice(SalesInvoice.objects.get(pk=invoice.pk), created_by=self.user)

        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)
        self.assertEqual(self._gl("1100"), Decimal("0.00"))
        self.assertTrue(ReceiptAllocation.objects.filter(invoice=invoice).exists())

    def test_reversal_passes_after_the_receipt_is_reversed(self):
        from retail.services import reverse_customer_receipt, reverse_sales_invoice

        invoice = self._posted_invoice()
        receipt = self._receipt(invoice, invoice.total)
        reverse_customer_receipt(receipt, created_by=self.user)

        reverse_sales_invoice(SalesInvoice.objects.get(pk=invoice.pk), created_by=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.REVERSED)
        # الفاتورة والتحصيل اتلغوا: الذمة صفر ولا رصيد دائن معلّق.
        self.assertEqual(self._gl("1100"), Decimal("0.00"))
        self.assertFalse(ReceiptAllocation.objects.filter(invoice=invoice, receipt__status="POSTED").exists())
