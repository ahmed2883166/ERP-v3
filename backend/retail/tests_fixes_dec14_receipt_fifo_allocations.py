"""بند 1: توزيع إيصال غير مخصص على فاتورتين — الأقدم أولًا (FIFO)."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import Product, ReceiptAllocation, SalesInvoice
from retail.services import create_customer_receipt, post_sales_invoice, sales_invoice_payment_map
from retail.tests import make_approver, make_company, submit_and_approve_invoice
from treasury.models import TreasuryAccount


class ReceiptFifoAllocationTests(TestCase):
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
            current_balance=Decimal("100000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="F1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("684"),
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
            source_id="f1",
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.cash.refresh_from_db()
        self.customer.refresh_from_db()

    def _approver(self):
        if not hasattr(self, "_approver_user"):
            self._approver_user = make_approver(self.company, self.branch)
        return self._approver_user

    def _posted_invoice(self, day):
        self.client.force_authenticate(user=self.user)
        created = self.client.post(
            "/api/retail/invoices/",
            {
                "company": self.company.pk,
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(day),
                "payment_method": "CREDIT",
                "lines": [{"product": self.product.pk, "quantity": 1, "discount_amount": 0}],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        invoice_id = created.data["id"]
        submit_and_approve_invoice(self.client, invoice_id, self._approver())
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def test_unallocated_receipt_goes_to_the_oldest_invoice_first(self):
        old = self._posted_invoice(datetime.date.today() - datetime.timedelta(days=5))
        new = self._posted_invoice(datetime.date.today())
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("1000"),
            receipt_date=datetime.date.today(),
            created_by=self.user,
        )
        status = sales_invoice_payment_map(self.company, [old, new])
        old_row, new_row = status[old.pk], status[new.pk]
        self.assertEqual(old_row["paid_amount"], Decimal("684.00"), old_row)
        self.assertEqual(old_row["payment_status"], "paid")
        self.assertEqual(new_row["paid_amount"], Decimal("316.00"), new_row)
        self.assertEqual(new_row["payment_status"], "partial")
        # التخصيص محفوظ على الإيصال نفسه (لا حساب عرض فقط): عمود
        # «الفواتير المسددة» يقرأه، وحارسه يمنع العكس من إضاعته.
        allocations = ReceiptAllocation.objects.filter(receipt__customer=self.customer).order_by(
            "invoice__invoice_date"
        )
        self.assertEqual([a.invoice_id for a in allocations], [old.pk, new.pk])
        self.assertEqual([a.amount for a in allocations], [Decimal("684.00"), Decimal("316.00")])
