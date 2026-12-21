"""رأس المال العامل كقائمة بنود ومقارنة فترة بفترة — أرقام على قيود حقيقية.

الشركة الاختبارية (نفس قيود اختبار النسب المالية لتثبيت التطابق):
  الربع الأول: مدين 1100 عملاء 40,000 · دائن 4300 إيراد 40,000
             مدين 5000 تكلفة 30,000 · دائن 2000 موردون 30,000

ومقارنة الفترتين: الربع الثاني إيراد 60,000 وتكلفة 45,000، والربع الأول
إيراد 40,000 وتكلفة 30,000 — كل بند يزيد 50% بالضبط.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounting.services import post_journal
from core.services import create_fiscal_year
from reports.export_specs import REPORT_SPECS
from reports.services import financial_ratios, period_comparison, working_capital_report
from retail.tests import make_company

D = Decimal


class WorkingCapitalAndPeriodComparisonTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        create_fiscal_year(cls.company, 2026)
        # الأرصدة الأساسية (الربع الأول + رصيد الميزانية في 31 ديسمبر).
        post_journal(
            company=cls.company,
            entry_date=datetime.date(2026, 3, 5),
            description="إيراد وأصل والتزام",
            lines=[
                {"account": "1100", "debit": D("40000"), "credit": D("0")},
                {"account": "4300", "debit": D("0"), "credit": D("40000")},
                {"account": "5000", "debit": D("30000"), "credit": D("0")},
                {"account": "2000", "debit": D("0"), "credit": D("30000")},
            ],
            branch=cls.branch,
        )
        # الربع الثاني: إيراد 60,000 وتكلفة 45,000 (زيادة 50% عن الربع الأول
        # في الإيراد والتكلفة، وصافي 15,000 مقابل 10,000).
        post_journal(
            company=cls.company,
            entry_date=datetime.date(2026, 5, 20),
            description="إيراد الربع الثاني",
            lines=[
                {"account": "1100", "debit": D("60000"), "credit": D("0")},
                {"account": "4300", "debit": D("0"), "credit": D("60000")},
            ],
            branch=cls.branch,
        )
        post_journal(
            company=cls.company,
            entry_date=datetime.date(2026, 5, 21),
            description="تكلفة الربع الثاني",
            lines=[
                {"account": "5000", "debit": D("45000"), "credit": D("0")},
                {"account": "2000", "debit": D("0"), "credit": D("45000")},
            ],
            branch=cls.branch,
        )

    # ————— رأس المال العامل —————

    def test_working_capital_equals_current_assets_minus_current_liabilities(self):
        report = working_capital_report(self.company, datetime.date(2026, 12, 31))
        self.assertEqual(report["current_assets"], "100000.00")
        self.assertEqual(report["current_liabilities"], "75000.00")
        self.assertEqual(report["working_capital"], "25000.00")
        # بلا تاريخ مقارنة: نفس اليوم من السنة السابقة — لا رصيد قبله.
        self.assertEqual(report["compare_as_of"], "2025-12-31")
        self.assertEqual(report["prior_working_capital"], "0.00")
        self.assertEqual(report["change"], "25000.00")
        # نسبة التداول من نفس الرقمين: 100,000 ÷ 75,000.
        self.assertEqual(report["current_ratio"], "1.3333")

    def test_working_capital_matches_the_ratios_screen(self):
        report = working_capital_report(self.company, datetime.date(2026, 12, 31))
        ratios = financial_ratios(
            self.company, datetime.date(2026, 1, 1), datetime.date(2026, 12, 31), compare_year=2025
        )
        # رقم واحد في مكانين: لا تعريف ثانٍ لرأس المال العامل.
        self.assertEqual(report["working_capital"], ratios["working_capital"]["value"])

    def test_working_capital_lists_the_accounts_of_both_sections(self):
        report = working_capital_report(self.company, datetime.date(2026, 12, 31))
        rows = {(row["side"], row["code"]): row for row in report["rows"]}
        self.assertEqual(rows[("asset", "1100")]["amount"], "100000.00")
        self.assertEqual(rows[("liability", "2000")]["amount"], "75000.00")
        # تاريخ مقارنة صريح قبل الحركات: الرصيد صفر والتغير كامل المبلغ.
        prior = working_capital_report(
            self.company, datetime.date(2026, 12, 31), compare_as_of=datetime.date(2026, 1, 31)
        )
        self.assertEqual(prior["prior_working_capital"], "0.00")
        self.assertEqual(prior["change"], "25000.00")

    # ————— مقارنة فترة بفترة —————

    def test_period_comparison_reports_amount_and_percent_per_line(self):
        report = period_comparison(
            self.company,
            datetime.date(2026, 4, 1),
            datetime.date(2026, 6, 30),
            datetime.date(2026, 1, 1),
            datetime.date(2026, 3, 31),
        )
        summary = {row["key"]: row for row in report["summary"]}
        self.assertEqual(summary["activity_revenue"]["period_a"], "60000.00")
        self.assertEqual(summary["activity_revenue"]["period_b"], "40000.00")
        self.assertEqual(summary["activity_revenue"]["change"], "20000.00")
        self.assertEqual(summary["activity_revenue"]["change_pct"], "50.00")
        self.assertEqual(summary["cogs"]["change_pct"], "50.00")
        self.assertEqual(summary["net_income"]["period_a"], "15000.00")
        self.assertEqual(summary["net_income"]["period_b"], "10000.00")
        self.assertEqual(summary["net_income"]["change"], "5000.00")
        self.assertEqual(summary["net_income"]["change_pct"], "50.00")
        self.assertEqual(report["period_a"]["days"], 91)
        self.assertEqual(report["period_b"]["days"], 90)

    def test_period_comparison_explains_a_missing_percentage(self):
        # فترة أساس بلا إيراد: الفرق يظهر بالمبلغ، والنسبة تُعلن سبب غيابها.
        report = period_comparison(
            self.company,
            datetime.date(2026, 4, 1),
            datetime.date(2026, 6, 30),
            datetime.date(2025, 1, 1),
            datetime.date(2025, 3, 31),
        )
        summary = {row["key"]: row for row in report["summary"]}
        self.assertIsNone(summary["activity_revenue"]["change_pct"])
        self.assertIn("أساس المقارنة صفر", summary["activity_revenue"]["note_ar"])
        self.assertEqual(summary["activity_revenue"]["change"], "60000.00")

    def test_period_comparison_details_every_account(self):
        report = period_comparison(
            self.company,
            datetime.date(2026, 4, 1),
            datetime.date(2026, 6, 30),
            datetime.date(2026, 1, 1),
            datetime.date(2026, 3, 31),
        )
        detail = {(row["section_key"], row["code"]): row for row in report["rows"]}
        self.assertEqual(detail[("activity_revenue", "4300")]["period_a"], "60000.00")
        self.assertEqual(detail[("cogs", "5000")]["period_b"], "30000.00")

    def test_endpoints_and_export_specs_are_registered(self):
        self.assertEqual(reverse("working-capital"), "/api/reports/working-capital/")
        self.assertEqual(reverse("period-comparison"), "/api/reports/period-comparison/")
        self.assertIn("working-capital", REPORT_SPECS)
        self.assertIn("period-comparison", REPORT_SPECS)
