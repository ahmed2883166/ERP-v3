"""دفعة ٢ — قوائم/نسب: ق-8 مجمل نشاط، ق-10 مقارنة مقفلة، ج-1 تقسيم 1900، ق-5 تأكيد جماعي."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.closing import close_fiscal_year
from accounting.models import ChartOfAccount
from accounting.services import get_or_create_account, post_journal
from budgets.tests import make_company
from core.services import create_fiscal_year
from reports.services import balance_sheet, balance_sheet_comparison, financial_ratios, income_statement

D = Decimal


def _post(company, day, lines, branch=None):
    return post_journal(
        company=company,
        entry_date=day,
        description="اختبار دفعة ٢",
        lines=[{"account": code, "debit": D(debit), "credit": D(credit)} for code, debit, credit in lines],
        branch=branch,
        confirm_negative_treasury=True,
        confirm_budget_overrun=True,
    )


class Fix2StatementsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy = create_fiscal_year(self.company, 2026)

    def test_gross_profit_is_activity_only(self):
        # مبيعات 100,000 وتكلفة 60,000 + مقاولات 50,000 وتكلفة مشروع 30,000
        # + فروق عملة 10,000 + مصروف 5,000: مجمل النشاط 60,000 وهامشه 0.4،
        # لا (160,000-60,000)/160,000. الصافي 65,000 كما هو.
        _post(
            self.company,
            datetime.date(2026, 3, 10),
            [
                ("1100", "100000", "0"),
                ("4000", "0", "100000"),
                ("5000", "60000", "0"),
                ("2000", "0", "60000"),
                ("1100", "50000", "0"),
                ("4300", "0", "50000"),
                ("6300", "30000", "0"),
                ("2000", "0", "30000"),
                ("1000", "10000", "0"),
                ("4710", "0", "10000"),
                ("6000", "5000", "0"),
                ("1000", "0", "5000"),
            ],
            branch=self.branch,
        )
        report = income_statement(self.company, datetime.date(2026, 1, 1), datetime.date(2026, 12, 31))
        self.assertEqual(report["revenue"], "160000.00")
        self.assertEqual(report["activity_revenue"], "150000.00")
        self.assertEqual(report["other_revenue"], "10000.00")
        self.assertEqual(report["gross_profit"], "60000.00")
        self.assertEqual(report["net_income"], "65000.00")
        ratios = financial_ratios(self.company, datetime.date(2026, 1, 1), datetime.date(2026, 12, 31), 2025)
        margin = next(r for r in ratios["ratios"] if r["key"] == "gross_margin")
        self.assertEqual(margin["value"], "0.4000")

    def test_branch_split_reclassifies_clearing_1900(self):
        branch_b = self.company.branches.create(name="فرع ب")
        get_or_create_account(self.company, "1900")
        _post(
            self.company,
            datetime.date(2026, 3, 10),
            [
                ("1200", "50000", "0"),
                ("1900", "0", "50000"),
            ],
            branch=branch_b,
        )
        bs = balance_sheet(self.company, datetime.date(2026, 12, 31), branch=branch_b)
        self.assertEqual(bs["assets"], "50000.00")
        self.assertEqual(bs["liabilities"], "50000.00")
        self.assertEqual(bs["statement_split"]["current_assets"], "50000.00")
        self.assertEqual(bs["statement_split"]["current_liabilities"], "50000.00")

    def test_closed_years_comparison_shows_closed_result(self):
        fy24 = create_fiscal_year(self.company, 2024)
        fy25 = create_fiscal_year(self.company, 2025)
        _post(self.company, datetime.date(2024, 6, 15), [("1000", "68000", "0"), ("4000", "0", "68000")])
        _post(self.company, datetime.date(2025, 6, 15), [("1000", "66000", "0"), ("4000", "0", "66000")])
        close_fiscal_year(self.company, fy24)
        close_fiscal_year(self.company, fy25)
        cmp = balance_sheet_comparison(self.company, datetime.date(2025, 12, 31), 2024)
        self.assertEqual(cmp["comparison"]["net_income"]["current"], "0.00")
        self.assertEqual(cmp["comparison"]["net_income_closed"]["current"], "66000.00")
        self.assertEqual(cmp["comparison"]["net_income_closed"]["prior"], "68000.00")
        self.assertEqual(cmp["comparison"]["net_income_effective"]["variance"], "-2000.00")

    def test_bulk_confirm_estimated_guided(self):
        long_term = ChartOfAccount.objects.create(
            company=self.company, code="2401", name_ar="تمويل طويلة الأجل", kind=ChartOfAccount.Kind.LIABILITY
        )
        financing = ChartOfAccount.objects.create(
            company=self.company, code="2400", name_ar="تمويل بنكي", kind=ChartOfAccount.Kind.LIABILITY
        )
        self.assertTrue(long_term.statement_class_estimated)
        self.assertTrue(financing.statement_class_estimated)
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(
            f"/api/accounting/accounts/confirm-estimated/?company={self.company.pk}",
            {"confirm_suggested": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        long_term.refresh_from_db()
        financing.refresh_from_db()
        # كلمة المدة الصريحة تُقترح وتُؤكَّد؛ «تمويل» وحدها تبقى لاختيار المستخدم.
        self.assertEqual(long_term.statement_class, "NON_CURRENT_LIABILITY")
        self.assertFalse(long_term.statement_class_estimated)
        self.assertTrue(financing.statement_class_estimated)
        resp = client.post(
            f"/api/accounting/accounts/confirm-estimated/?company={self.company.pk}",
            {"items": [{"id": financing.pk, "statement_class": "NON_CURRENT_LIABILITY"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        financing.refresh_from_db()
        self.assertEqual(financing.statement_class, "NON_CURRENT_LIABILITY")
        self.assertFalse(financing.statement_class_estimated)
