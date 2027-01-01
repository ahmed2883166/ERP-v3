"""fixes18 A — عزل تقارير الشركات، ميزان كل الفروع، فترات السنة، نداء الفترات."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, post_journal, seed_default_chart
from core.models import FiscalYear, Period, User
from core.services import create_company_with_setup, create_fiscal_year
from core.tests_branch_scoping import make_company


class Fixes18ATests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.other = create_company_with_setup(name="شركة أخرى", currency_code="EGP", country="EG")
        seed_default_chart(cls.other)

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.other.refresh_from_db()

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_reports_other_company_forbidden_superuser_allowed(self):
        resp = self._client(self.admin).get(f"/api/reports/income-statement/?company={self.other.pk}")
        self.assertEqual(resp.status_code, 403, resp.content)
        resp = self._client(self.admin).get(f"/api/reports/income-statement/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        superuser = User.objects.create_superuser(username="root18", password="pass1234")
        resp = self._client(superuser).get(f"/api/reports/income-statement/?company={self.other.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_trial_balance_defaults_to_all_branches(self):
        create_fiscal_year(self.company, 2026)
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 6, 15),
            description="قيد بلا فرع",
            lines=[
                {"account": get_account(self.company, "1000"), "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal("500")},
            ],
            created_by=self.admin,
            branch=None,
        )
        resp = self._client(self.admin).get(f"/api/accounting/trial-balance/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["rows"] if isinstance(resp.data, dict) and "rows" in resp.data else resp.data
        cash = [r for r in rows if str(r.get("code")) == "1000"]
        self.assertTrue(cash, resp.data)
        self.assertEqual(Decimal(str(cash[0]["debit"])), Decimal("500"))

    def test_fiscal_year_api_create_builds_12_periods(self):
        resp = self._client(self.admin).post(
            f"/api/core/fiscal-years/?company={self.company.pk}",
            {"name": "2030", "start_date": "2030-01-01", "end_date": "2030-12-31"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        fy = FiscalYear.objects.get(company=self.company, name="2030")
        periods = list(fy.periods.order_by("start_date"))
        self.assertEqual(len(periods), 12)
        self.assertEqual(periods[0].start_date, datetime.date(2030, 1, 1))
        self.assertEqual(periods[-1].end_date, datetime.date(2030, 12, 31))

    def test_periods_endpoint_no_500_and_company_scoped(self):
        fy = create_fiscal_year(self.company, 2026)
        other_fy = create_fiscal_year(self.other, 2026)
        client = self._client(self.admin)
        resp = client.get("/api/core/periods/")
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        # عدد الفترات صار يتبع عدد السنوات المالية للشركة (سنوات الإعداد +
        # ٢٠٢٦ المنشأة هنا)، فالمعروض هو فترات هذه الشركة وحدها، وفترات
        # الشركة الأخرى لا تظهر إطلاقًا.
        company_periods = Period.objects.filter(fiscal_year__company=self.company).count()
        self.assertEqual(len(data), company_periods)
        other_period_ids = set(Period.objects.filter(fiscal_year=other_fy).values_list("pk", flat=True))
        returned_ids = {row["id"] for row in data}
        self.assertFalse(other_period_ids & returned_ids)
        resp = client.get(f"/api/core/periods/?fiscal_year={fy.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        self.assertEqual(len(data), 12)
        resp = client.get(f"/api/core/periods/?fiscal_year={other_fy.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        self.assertEqual(len(data), 0)
