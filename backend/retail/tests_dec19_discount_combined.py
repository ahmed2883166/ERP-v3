"""MH-001 — الخصم الكلي (بنود + مستند) في فحص واحد، ومفحوص عند الترحيل.

كان خصم البند وخصم المستند يُفحصان منفصلين، فـ1000 + 1000 على فاتورة
10000 (20%) يمرّان رغم أن الحد 10%، وتقليص الكميات بعد ضبط الخصم يرفع
النسبة الفعلية بلا أي فحص جديد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from core.models import User
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock
from retail.services import post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount


class CombinedDiscountTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        roles = seed_default_roles(cls.company)
        cls.sales = User.objects.create_user(
            username="sales-discount", password="x", company=cls.company, branch=cls.branch
        )
        assign_role(cls.sales, roles["sales"], cls.company, cls.branch)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف خصم",
            sku="DISC-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("500"))
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("100000"),
        )

    def setUp(self):
        self.client = APIClient()

    def _body(self, line_discount, doc_discount):
        return {
            "branch": self.branch.pk,
            "payment_method": "CREDIT",
            "invoice_date": str(datetime.date.today()),
            "discount_total": doc_discount,
            "lines": [
                {
                    "product": self.product.pk,
                    "quantity": "100",
                    "price": "100",
                    "discount_amount": line_discount,
                }
            ],
        }

    def test_line_plus_document_discount_over_the_limit_needs_approval(self):
        self.client.force_authenticate(user=self.sales)
        resp = self.client.post("/api/retail/invoices/", self._body("1000", "1000"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_discount_within_the_limit_is_accepted(self):
        self.client.force_authenticate(user=self.sales)
        resp = self.client.post("/api/retail/invoices/", self._body("500", "500"), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_posting_rechecks_the_combined_discount(self):
        """خصم ضُبط على بنود ثم قُلّصت — الفحص عند الترحيل يمسكها."""
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=None,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            created_by=self.sales,
            discount_total=Decimal("500"),
            discount_total_fc=Decimal("500"),
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("100"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
            discount_amount=Decimal("500"),
        )
        invoice.subtotal = Decimal("10000")
        invoice.total = Decimal("9000")
        invoice.save(update_fields=["subtotal", "total"])
        # تقليص الكمية إلى 10 يترك الخصم 1000 على 1000 = 100%.
        line.quantity = Decimal("10")
        line.save(update_fields=["quantity"])
        with self.assertRaises(ValueError):
            post_sales_invoice(invoice, created_by=self.sales)
