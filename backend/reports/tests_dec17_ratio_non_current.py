"""النسب المالية تفصل الخصم غير المتداول عن المتداول (بند 1/18).

قبل الإصلاح كان `total_liabilities = current_liabilities` حرفيًا، فقرض
طويل الأجل يخفض النسبة الجارية والسريعة كأنه مستحق خلال السنة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import post_journal
from currency.tests import make_company
from reports.services import balance_sheet, financial_ratios


class RatioNonCurrentLiabilitiesTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        # التصنيف صار من حقل term لا من الاسم (١٧ ديسمبر): القرض الطويل
        # الأجل يُوسم صراحة غير متداول، والاسم وحده لم يعد يحكم.
        ChartOfAccount.objects.create(
            company=self.company,
            code="2400",
            name_ar="قروض بنكية طويلة الأجل",
            kind=ChartOfAccount.Kind.LIABILITY,
            term=ChartOfAccount.Term.NON_CURRENT,
        )
        self.date_from = datetime.date(2026, 1, 1)
        self.date_to = datetime.date(2026, 1, 31)

    def _post(self, lines, day=datetime.date(2026, 1, 15)):
        post_journal(
            company=self.company,
            entry_date=day,
            description="قيد اختبار الخصم غير المتداول",
            lines=[{"account": code, "debit": debit, "credit": credit} for code, debit, credit in lines],
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def test_long_term_loan_stays_out_of_current_liabilities(self):
        # عملاء 100,000 (إيراد 100,000)، مخزون 40,000 مقابل موردين 40,000،
        # وقرض بنكي طويل الأجل 60,000 على حساب 2400 نقدًا.
        self._post([("1100", "100000", 0), ("4000", 0, "100000")])
        self._post([("1200", "40000", 0), ("2000", 0, "40000")])
        self._post([("1000", "60000", 0), ("2400", 0, "60000")])

        result = financial_ratios(self.company, self.date_from, self.date_to, 2025)
        components = result["components"]
        ratios = {r["key"]: r for r in result["ratios"]}

        self.assertEqual(Decimal(components["current_liabilities"]), Decimal("40000.00"))
        self.assertEqual(Decimal(components["non_current_liabilities"]), Decimal("60000.00"))
        self.assertEqual(Decimal(components["total_liabilities"]), Decimal("100000.00"))

        # أصول متداولة 200,000 ÷ خصوم متداولة 40,000 = 5 (كانت 2 قبل الإصلاح).
        self.assertEqual(ratios["current_ratio"]["value"], "5.0000")
        self.assertEqual(ratios["quick_ratio"]["value"], "4.0000")
        # مديونية/أصول = 100,000 ÷ 200,000، ومديونية/حقوق = 100,000 ÷ 100,000.
        self.assertEqual(ratios["debt_to_assets"]["value"], "0.5000")
        self.assertEqual(ratios["debt_to_equity"]["value"], "1.0000")

        # إجمالي الخصوم يبقى خصوم الميزانية كاملة.
        sheet = balance_sheet(self.company, self.date_to)
        self.assertTrue(sheet["balanced"])
        self.assertEqual(Decimal(components["total_liabilities"]), Decimal(sheet["liabilities"]))
