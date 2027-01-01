"""دفعة 10 — A8: تكرار بنود مرتجع البيع لا يُجمَع في فحص الكمية.

فاتورة باعت 2، ومرتجع بسطرين كل منهما 2: كان كل سطر يُفحص وحده مقابل
المباع فيمرّان معًا، فيُرد 4 من 2 (مخزون وذمة أكثر مما بِيع).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesReturn
from retail.services import post_sales_return
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def make_company():
    company = create_company_with_setup(name="شركة تكرار بنود المرتجع")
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


class DuplicateReturnLinesTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("0"))
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="A8-1",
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

    def _credit_invoice(self, quantity="2"):
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(self.today),
                "payment_method": "CREDIT",
                "lines": [{"product": self.product.pk, "quantity": quantity, "unit_price": "1000", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return SalesInvoice.objects.get(pk=resp.data["id"])

    def test_two_unlinked_lines_summed_against_sold(self):
        invoice = self._credit_invoice("2")
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=self.today,
        )
        for _ in range(2):
            ret.lines.create(
                product=self.product, quantity=Decimal("2"), unit_price=Decimal("400"), tax_rate=Decimal("0")
            )
        with self.assertRaises(ValueError) as ctx:
            post_sales_return(ret, created_by=self.user)
        self.assertIn("تتجاوز الكمية المباعة", str(ctx.exception))

    def test_two_lines_on_same_invoice_line_summed(self):
        invoice = self._credit_invoice("2")
        invoice_line = invoice.lines.first()
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=self.today,
        )
        for _ in range(2):
            ret.lines.create(
                product=self.product,
                invoice_line=invoice_line,
                quantity=Decimal("2"),
                unit_price=Decimal("400"),
                tax_rate=Decimal("0"),
            )
        with self.assertRaises(ValueError) as ctx:
            post_sales_return(ret, created_by=self.user)
        self.assertIn("تتجاوز الكمية المباعة", str(ctx.exception))

    def test_single_line_within_sold_still_posts(self):
        invoice = self._credit_invoice("2")
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=self.today,
        )
        # تكلفة صريحة: المرتجع غير المرتبط بسطر فاتورة لا يخمّن التكلفة
        # الحالية — التست يختبر سقف الكمية لا التكلفة.
        ret.lines.create(
            product=self.product,
            quantity=Decimal("2"),
            unit_price=Decimal("400"),
            tax_rate=Decimal("0"),
            unit_cost=Decimal("400"),
        )
        post_sales_return(ret, created_by=self.user)
        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.POSTED)
