"""اختبارات بحث وفلترة القيود (?search= و ?status= و ?date_from/?date_to=)."""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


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


class JournalSearchTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.qs = f"?company={self.company.pk}"
        self.cash = get_account(self.company, "1000")
        self.revenue = get_account(self.company, "4000")
        d1 = datetime.date(2026, 1, 10)
        d2 = datetime.date(2026, 2, 15)
        d3 = datetime.date(2026, 3, 20)
        self.j1 = JournalEntry.objects.create(
            company=self.company,
            number="JE-001",
            entry_date=d1,
            status=JournalEntry.Status.POSTED,
            description="قيد مبيعات يناير",
        )
        self.j2 = JournalEntry.objects.create(
            company=self.company,
            number="JE-002",
            entry_date=d2,
            status=JournalEntry.Status.DRAFT,
            description="قيد مشتريات فبراير",
        )
        self.j3 = JournalEntry.objects.create(
            company=self.company,
            number="JE-003",
            entry_date=d3,
            status=JournalEntry.Status.POSTED,
            description="قيد مبيعات مارس",
        )

    def _list(self, path):
        resp = self.client.get(path)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data["results"] if isinstance(resp.data, dict) else resp.data

    def _numbers(self, rows):
        return {r["number"] for r in rows}

    def test_search_by_number(self):
        rows = self._list(f"/api/accounting/journals/{self.qs}&search=JE-002")
        self.assertEqual(self._numbers(rows), {"JE-002"})

    def test_search_by_description(self):
        rows = self._list(f"/api/accounting/journals/{self.qs}&search=مبيعات")
        self.assertEqual(self._numbers(rows), {"JE-001", "JE-003"})

    def test_status_filter(self):
        rows = self._list(f"/api/accounting/journals/{self.qs}&status=POSTED")
        self.assertEqual(self._numbers(rows), {"JE-001", "JE-003"})
        rows = self._list(f"/api/accounting/journals/{self.qs}&status=DRAFT")
        self.assertEqual(self._numbers(rows), {"JE-002"})

    def test_date_range(self):
        rows = self._list(f"/api/accounting/journals/{self.qs}&date_from=2026-02-01&date_to=2026-02-28")
        self.assertEqual(self._numbers(rows), {"JE-002"})
        rows = self._list(f"/api/accounting/journals/{self.qs}&date_from=2026-03-01")
        self.assertEqual(self._numbers(rows), {"JE-003"})

    def test_combined_search_status_dates(self):
        rows = self._list(
            f"/api/accounting/journals/{self.qs}&search=مبيعات&status=POSTED&date_from=2026-03-01&date_to=2026-03-31"
        )
        self.assertEqual(self._numbers(rows), {"JE-003"})

    def test_search_empty(self):
        rows = self._list(f"/api/accounting/journals/{self.qs}&search=ZZZNOTFOUND")
        self.assertEqual(rows, [])
