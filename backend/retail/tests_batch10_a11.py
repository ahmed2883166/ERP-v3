"""دفعة 10 — A11 (الجزء الثاني): نسبة ضريبة بند المرتجع حرة داخل السقف.

بند مرتجع مرتبط ببند فاتورة بنسبة 14% كان يقبل نسبة 0% (أو أي نسبة
تحت السقف)، فيُعاد للعميل ضريبة لم تُحصَّل أو تبقى ضريبة البيع معلقة.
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
    company = create_company_with_setup(name="شركة ضريبة المرتجع")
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


class SalesReturnTaxRateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("0"))
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="A11-1",
            purchase_price=Decimal("400"),
            sale_price=Decimal("1000"),
            tax_rate=Decimal("14"),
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
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(self.today),
                "payment_method": "CREDIT",
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_price": "1000", "tax_rate": "14"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.invoice = SalesInvoice.objects.get(pk=resp.data["id"])

    def test_return_tax_rate_must_match_invoice_line(self):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice,
            return_date=self.today,
        )
        ret.lines.create(
            product=self.product,
            invoice_line=self.invoice.lines.first(),
            quantity=Decimal("1"),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("5"),
        )
        with self.assertRaises(ValueError) as ctx:
            post_sales_return(ret, created_by=self.user)
        self.assertIn("نسبة ضريبة", str(ctx.exception))

    def test_zero_tax_rate_inherits_invoice_line(self):
        # صفر = غير محدد: يورّث ضريبة بند الفاتورة بدل الرفض.
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice,
            return_date=self.today,
        )
        ret.lines.create(
            product=self.product,
            invoice_line=self.invoice.lines.first(),
            quantity=Decimal("1"),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(ret, created_by=self.user)
        self.assertEqual(ret.lines.get().tax_rate, Decimal("14"))

    def test_return_with_invoice_tax_rate_posts(self):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice,
            return_date=self.today,
        )
        ret.lines.create(
            product=self.product,
            invoice_line=self.invoice.lines.first(),
            quantity=Decimal("1"),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("14"),
        )
        post_sales_return(ret, created_by=self.user)
        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.POSTED)
