"""طريقة الدفع تتبع نوع حساب الخزينة (عيب مؤكد من أحمد).

فاتورة BANK على درج نقدي كانت تُقبل: الدفعة تُسجَّل بنكًا والنقد يدخل الدرج
فعلًا، وإغلاق الوردية يحسب النقد وحده ⇒ عجز وهمي. والعكس في النقدي على بنك.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice
from retail.tests import make_company
from treasury.models import TreasuryAccount


class PaymentMethodAccountTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="درج النقدية",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("0"),
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="الحساب البنكي",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            current_balance=Decimal("0"),
        )
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل طرق دفع", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company, name="صنف طرق دفع", sku="PM-1", purchase_price=Decimal("10"), sale_price=Decimal("20")
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _post(self, method, account):
        return self.client.post(
            f"/api/retail/invoices/?company={self.company.id}",
            {
                "branch": self.branch.id,
                "payment_method": method,
                "treasury_account": account.id,
                "invoice_date": "2027-06-01",
                "customer": self.customer.id,
                "lines": [{"product": self.product.id, "quantity": "1", "unit_price": "20", "description": "بند"}],
            },
            format="json",
        )

    def test_bank_invoice_on_a_cash_drawer_is_refused(self):
        resp = self._post(SalesInvoice.PaymentMethod.BANK, self.cash)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("treasury_account", resp.data)

    def test_cash_invoice_on_a_bank_account_is_refused(self):
        resp = self._post(SalesInvoice.PaymentMethod.CASH, self.bank)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("treasury_account", resp.data)

    def test_an_unknown_method_is_refused(self):
        resp = self._post("TRANSFER", self.bank)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("payment_method", resp.data)

    def test_a_matching_pair_passes_the_guard(self):
        resp = self._post(SalesInvoice.PaymentMethod.BANK, self.bank)
        self.assertEqual(resp.status_code, 201, resp.content)
