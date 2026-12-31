"""fixes29 — البنود المنخفضة في الشركاء: NaN/Infinity، سقف أيام السداد،
وقراءة الحساب من الدليل بدل إنشائه بمسار مختلف."""

from decimal import Decimal
from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules
from partners import services as partner_services
from partners.services import adjust_customer_opening_balance, create_customer_with_opening
from permissions.services import assign_role, seed_default_roles

TERMS_URL = "/api/partners/payment-terms/"
CUSTOMERS_URL = "/api/partners/customers/"


class PartnersLowsBase(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة الشركاء", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        create_fiscal_year(self.company, 2026)
        create_fiscal_year(self.company, 2027)
        self.admin = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.admin, roles["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)


class OpeningBalanceParsingTests(PartnersLowsBase):
    def test_nan_and_infinity_refused(self):
        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("1000"))
        url = f"{CUSTOMERS_URL}{customer.pk}/adjust-opening-balance/"
        for raw in ("NaN", "Infinity", "-Infinity"):
            resp = self.client.post(url, {"new_opening_balance": raw, "reason": "تصحيح"}, format="json")
            self.assertEqual(resp.status_code, 400, resp.content)
            customer.refresh_from_db()
            self.assertEqual(customer.opening_balance, Decimal("1000"))

    def test_adjust_reads_accounts_from_the_chart(self):
        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("1000"))
        # بند ٤: حساب الذمم صار يمر بـcustomer_control_account (الربط ثم 1100)،
        # وحساب رأس المال عبر opening_equity_account (الربط ثم 3100) —
        # لا كود محفور في أي المسارين.
        with (
            mock.patch(
                "partners.services.opening_equity_account", wraps=partner_services.opening_equity_account
            ) as chart_spy,
            mock.patch(
                "partners.services.customer_control_account", wraps=partner_services.customer_control_account
            ) as control_spy,
        ):
            adjust_customer_opening_balance(
                customer=customer, new_opening_balance="2000", reason="تصحيح", actor=self.admin
            )
        self.assertGreaterEqual(control_spy.call_count, 1)
        self.assertGreaterEqual(chart_spy.call_count, 1)


class PaymentTermDaysCapTests(PartnersLowsBase):
    def test_huge_days_refused(self):
        resp = self.client.post(TERMS_URL, {"name": "آجل ضخم", "days": 999999999}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("days", resp.data)
