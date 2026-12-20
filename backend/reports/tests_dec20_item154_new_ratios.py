"""١٥٤ — نسبتان ناقصتان في التقرير المالي: دوران الأصول وتغطية الفائدة،
ورأس المال العامل كمبلغ مستقل.

التقرير كان يعرض نسب السيولة والربحية والمديونية وأيام التحصيل/المخزون/
السداد، وناقصه معدل دوران الأصول (كفاءة استخدام الأصل)، ورأس المال العامل
(الفجوة بين المتداول والالتزام المتداول)، وتغطية الفائدة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import post_journal
from core.services import create_fiscal_year
from purchasing.tests import make_company
from reports.services import financial_ratios

D = Decimal


class NewRatioTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        # إيراد 120,000 · أصل متداول 40,000 · التزام متداول 25,000.
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 3, 5),
            description="إيراد وأصل والتزام",
            lines=[
                {"account": "1100", "debit": D("40000"), "credit": D("0")},
                {"account": "4300", "debit": D("0"), "credit": D("120000")},
                {"account": "5000", "debit": D("105000"), "credit": D("0")},
                {"account": "2000", "debit": D("0"), "credit": D("25000")},
            ],
            branch=self.branch,
        )

    def test_asset_turnover_and_working_capital_are_reported(self):
        report = financial_ratios(
            self.company,
            datetime.date(2026, 1, 1),
            datetime.date(2026, 12, 31),
            compare_year=2025,
        )
        rows = {row["key"]: row for row in report["ratios"]}
        self.assertIn("asset_turnover", rows)
        self.assertEqual(rows["asset_turnover"]["unit"], "times")
        self.assertIsNotNone(rows["asset_turnover"]["value"])
        # رأس المال العامل مبلغ لا نسبة: 40,000 − 25,000 في حقل مستقل.
        self.assertEqual(report["working_capital"]["value"], "15000.00")
        self.assertEqual(report["working_capital"]["unit"], "money")

    def test_interest_coverage_is_null_with_a_clear_note_when_no_account_matches(self):
        report = financial_ratios(
            self.company,
            datetime.date(2026, 1, 1),
            datetime.date(2026, 12, 31),
            compare_year=2025,
        )
        rows = {row["key"]: row for row in report["ratios"]}
        self.assertIn("interest_coverage", rows)
        # لا حساب فائدة في الدليل: null برسالة صريحة، مش صفر ومش قسمة على صفر.
        self.assertIsNone(rows["interest_coverage"]["value"])
        # الرسالة تعدّد حسابات المصروف التي نظر فيها التقرير ليربط المستخدم حسابها.
        self.assertIn("لا يوجد حساب مصروف مطابق للفائدة", rows["interest_coverage"]["note_ar"])
        self.assertIn("6010", rows["interest_coverage"]["note_ar"])
        self.assertIsNone(report["interest_expense_source"])
        self.assertEqual(report["interest_expense_accounts"], [])
