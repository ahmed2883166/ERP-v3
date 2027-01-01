"""دفعة 10 — A13: المستحق الفرعي للعميل = رصيد 1100 الدفتري.

سيناريو المراجعة: عميل برصيد افتتاحي 300 + فاتورة آجلة 1000 + إيصال
1000 → المستحق الفرعي كان 600 والدفتري 300، لسببين:
  (1) الإيصال المخصص جزئيًا يُستثنى من مجمع الإيصالات بالكامل فيسقط
      متبقيه غير المخصص (300).
  (2) الرصيد الافتتاحي كان يُستهلك من المجمع غير المخصص وحده، ولا
      تلمسه تخصيصات الإيصالات المخزَّنة — فيبقى الافتتاحي مستحقًا
      بينما إيصال مخصص سدده فعلًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice
from retail.services import customer_outstanding
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def make_company():
    company = create_company_with_setup(name="شركة مستحق العميل والافتتاحي")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class CustomerSubledgerEqualsLedgerTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("300"))
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="A13-1",
            purchase_price=Decimal("400"),
            sale_price=Decimal("1000"),
            cost_method="AVG",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("400"),
            created_by=self.user,
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("5000"),
            transaction_date=datetime.date(2026, 1, 2),
            description="تمويل",
            created_by=self.user,
        )
        self.today = datetime.date.today()

    def _gl(self):
        lines = effective_journal_lines(self.company).filter(account=get_account(self.company, "1100"))
        return sum((line.debit - line.credit for line in lines), Decimal("0"))

    def _invoice(self, total="1000"):
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(self.today),
                "payment_method": "CREDIT",
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": total, "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return SalesInvoice.objects.get(pk=resp.data["id"])

    def _receipt(self, amount):
        resp = self.client.post(
            "/api/retail/customer-receipts/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "treasury_account": self.cash.pk,
                "receipt_date": str(self.today),
                "amount": amount,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_opening_plus_invoice_minus_receipt_matches_ledger(self):
        self._invoice("1000")
        self._receipt("1000")
        # الافتتاحي 300 أقدم دين سُدِّد أولًا، ويتبقى 300 على الفاتورة.
        self.assertEqual(self._gl(), Decimal("300"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("300.00"))

    def test_receipt_covering_everything_leaves_zero(self):
        self._invoice("1000")
        self._receipt("1300")
        self.assertEqual(self._gl(), Decimal("0"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("0.00"))
