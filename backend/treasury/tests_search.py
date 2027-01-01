"""اختبارات بحث وفلترة قوائم الخزينة (?search= و ?date_from/?date_to=)."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction


def make_company():
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin",
        password="x",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class TreasurySearchTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.qs = f"?company={self.company.pk}"
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق الرئيسي",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك مصر — جاري",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        self.revenue = get_account(self.company, "4000")
        d1 = datetime.date(2026, 1, 10)
        d2 = datetime.date(2026, 2, 15)
        d3 = datetime.date(2026, 3, 20)
        self.t1 = TreasuryTransaction.objects.create(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("1000"),
            transaction_date=d1,
            description="تحصيل مبيعات يناير",
            counterpart_account=self.revenue,
        )
        self.t2 = TreasuryTransaction.objects.create(
            company=self.company,
            treasury_account=self.bank,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=Decimal("500"),
            transaction_date=d2,
            description="سداد إيجار فبراير",
            counterpart_account=self.revenue,
        )
        self.t3 = TreasuryTransaction.objects.create(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("2000"),
            transaction_date=d3,
            description="تحصيل مبيعات مارس",
            counterpart_account=self.revenue,
        )

    def _list(self, path):
        resp = self.client.get(path)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data["results"] if isinstance(resp.data, dict) else resp.data

    # -- حسابات الخزينة -------------------------------------------------------
    def test_account_search_by_name(self):
        rows = self._list(f"/api/treasury/accounts/{self.qs}&search=الصندوق")
        self.assertEqual({r["name"] for r in rows}, {"الصندوق الرئيسي"})
        rows = self._list(f"/api/treasury/accounts/{self.qs}&search=بنك مصر")
        self.assertEqual({r["name"] for r in rows}, {"بنك مصر — جاري"})

    def test_account_search_empty(self):
        rows = self._list(f"/api/treasury/accounts/{self.qs}&search=ZZZNOTFOUND")
        self.assertEqual(rows, [])

    # -- حركات الخزينة --------------------------------------------------------
    def test_transaction_search_by_description(self):
        rows = self._list(f"/api/treasury/transactions/{self.qs}&search=تحصيل مبيعات")
        self.assertEqual(len(rows), 2)
        self.assertEqual({r["description"] for r in rows}, {"تحصيل مبيعات يناير", "تحصيل مبيعات مارس"})

    def test_transaction_search_by_account_name(self):
        rows = self._list(f"/api/treasury/transactions/{self.qs}&search=بنك مصر")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["description"], "سداد إيجار فبراير")

    def test_transaction_date_range(self):
        rows = self._list(f"/api/treasury/transactions/{self.qs}&date_from=2026-02-01&date_to=2026-02-28")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["description"], "سداد إيجار فبراير")
        rows = self._list(f"/api/treasury/transactions/{self.qs}&date_from=2026-03-01")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["description"], "تحصيل مبيعات مارس")

    def test_transaction_combined_search_dates(self):
        rows = self._list(f"/api/treasury/transactions/{self.qs}&search=تحصيل&date_from=2026-03-01&date_to=2026-03-31")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["description"], "تحصيل مبيعات مارس")

    def test_transaction_search_empty(self):
        rows = self._list(f"/api/treasury/transactions/{self.qs}&search=ZZZNOTFOUND")
        self.assertEqual(rows, [])
