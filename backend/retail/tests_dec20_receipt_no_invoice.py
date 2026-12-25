"""إيصال قبض من عميل بلا فاتورة: المبلغ يصير دفعة مقدمة (2140) لا رصيدًا على 1100.

الشاشة ترسل `manual_allocations: false` حين لا تجد فاتورة تختارها، والخدمة
كانت تُنشئ الدفعة المقدمة في مسار التوزيع اليدوي وحده. النتيجة: المبلغ
دائن على 1100 فالعميل يبدو مدينًا وهو دافع، ولا دفعة مقدمة تُخصم تلقائيًا
على أول فاتورة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account
from partners.services import create_customer_with_opening
from retail.models import CustomerAdvance, CustomerReceipt, Product, SalesInvoice, Stock
from retail.tests import make_approver, make_company, submit_and_approve_invoice
from treasury.models import TreasuryAccount


class ReceiptWithoutInvoiceTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        self.treasury = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل بلا فاتورة", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="RCP-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("100"))

    def _net(self, code):
        total = Decimal("0")
        for line in effective_journal_lines(self.company).filter(account__code=code):
            total += (line.debit or Decimal("0")) - (line.credit or Decimal("0"))
        return total

    def _receipt(self, amount="5000", **extra):
        payload = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "treasury_account": self.treasury.pk,
            "receipt_date": str(self.today),
            "amount": amount,
            # زي ما الشاشة بتبعت بالظبط لما مفيش فواتير تختارها.
            "manual_allocations": False,
        }
        payload.update(extra)
        return self.client.post("/api/retail/customer-receipts/", payload, format="json")

    def _invoice(self, qty="80"):
        created = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": str(self.today),
                "lines": [{"product": self.product.pk, "quantity": qty, "price": "100"}],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        invoice_id = created.data["id"]
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        posted = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        return SalesInvoice.objects.get(pk=invoice_id)

    def test_receipt_without_invoice_becomes_a_customer_advance(self):
        resp = self._receipt()
        self.assertEqual(resp.status_code, 201, resp.content)
        receipt = CustomerReceipt.objects.get(pk=resp.data["id"])
        advance = CustomerAdvance.objects.filter(source_receipt=receipt).first()
        self.assertIsNotNone(advance, "الإيصال بلا فاتورة لم يُنشئ دفعة مقدمة")
        self.assertEqual(advance.amount, Decimal("5000.00"))
        # 1100 صفر: القبض دائن 5,000 وإعادة التصنيف مدين 5,000.
        self.assertEqual(self._net("1100"), Decimal("0.00"))
        # 2140 دائن 5,000 التزامًا على الشركة.
        self.assertEqual(self._net("2140"), Decimal("-5000.00"))

    def test_advance_is_consumed_on_the_first_invoice(self):
        self.assertEqual(self._receipt().status_code, 201)
        self._invoice(qty="80")  # 8,000 آجلة
        # الدفعة المقدمة خُصمت تلقائيًا: 1100 = 8,000 − 5,000 = 3,000.
        self.assertEqual(self._net("1100"), Decimal("3000.00"))
        self.assertEqual(self._net("2140"), Decimal("0.00"))

    def test_automatic_fifo_receipt_on_existing_invoice_creates_no_advance(self):
        self._invoice(qty="20")  # 2,000 مستحقة
        resp = self._receipt(amount="2000")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertFalse(CustomerAdvance.objects.filter(company=self.company).exists())
        self.assertEqual(self._net("1100"), Decimal("0.00"))
