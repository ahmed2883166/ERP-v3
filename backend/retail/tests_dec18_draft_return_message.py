"""بند L-038 — رسالة منع العكس تذكر أرقام المرتجعات المسودة.

المرتجع المسودة بلا رقم قبل الترحيل، فكانت الرسالة تُطبع «()» بلا أي
مرجع. الآن تذكر «مسودة #<المعرّف>» فيعرف المستخدم أي مستند يفتح.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, SalesReturn
from retail.services import post_sales_invoice, reverse_sales_invoice
from retail.tests import make_approver, make_company, submit_and_approve_invoice


class DraftReturnMessageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="L38-1",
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
            source_id="l38",
        )

    def setUp(self):
        self.customer.refresh_from_db()

    def _posted_invoice(self):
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
        return SalesInvoice.objects.get(pk=invoice.pk)

    def test_message_names_the_draft_return(self):
        invoice = self._posted_invoice()
        draft = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            sales_invoice=invoice,
            customer=self.customer,
            return_date=datetime.date.today(),
            status=SalesReturn.Status.DRAFT,
            created_by=self.user,
        )
        with self.assertRaises(ValueError) as ctx:
            reverse_sales_invoice(invoice, created_by=self.user)
        self.assertIn(f"مسودة #{draft.pk}", str(ctx.exception))
