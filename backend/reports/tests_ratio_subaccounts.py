"""النسب المالية تجمّع الحسابات الفرعية تحت جذورها.

قبل الإصلاح كانت المكوّنات تقرأ أكواد الجذور فقط (1100/1120/2000/
1200) والخصوم المتداولة من قائمة أكواد ثابتة، فتسقط أرصدة حسابات
مخصصة مثل 1101 و2001 من أيام التحصيل/السداد والمخزون والنسبة الجارية
رغم أنها داخل الميزانية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import post_journal
from currency.tests import make_company
from reports.services import balance_sheet, financial_ratios


class RatioSubAccountAggregationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.date_from = datetime.date(2026, 1, 1)
        self.date_to = datetime.date(2026, 1, 31)
        self.day = datetime.date(2026, 1, 15)

    def _account(self, code, name, kind, parent_code=None):
        parent = None
        if parent_code:
            parent = ChartOfAccount.objects.get(company=self.company, code=parent_code)
        return ChartOfAccount.objects.create(company=self.company, code=code, name_ar=name, kind=kind, parent=parent)

    def _post(self, lines):
        post_journal(
            company=self.company,
            entry_date=self.day,
            description="قيد اختبار تجميع الحسابات الفرعية",
            lines=[{"account": code, "debit": d, "credit": c} for code, d, c in lines],
            created_by=self.user,
            confirm_negative_treasury=True,
            # التجميع يُختبر على رصيد الجذر نفسه + أبنائه، فالأرصدة على الجذر
            # هنا تحاكي قيودًا سابقة لمنع الترحيل على الحسابات الأب.
            allow_parent_account=True,
        )

    def test_sub_accounts_enter_ratio_components_and_match_balance_sheet(self):
        asset = ChartOfAccount.Kind.ASSET
        liability = ChartOfAccount.Kind.LIABILITY
        self._account("1101", "عملاء مخصصون", asset, "1100")
        self._account("1121", "تأمين مخصص", asset, "1120")
        self._account("1201", "مخزون مخصص", asset, "1200")
        self._account("2001", "موردون مخصصون", liability, "2000")
        # حفيد: تابع لفرعي، لا للجذر مباشرة.
        self._account("2002", "موردون فرعيون", liability, "2001")
        # جذر خصوم مخصص جديد خارج قائمة الأكواد الثابتة.
        self._account("2400", "التزامات مخصصة", liability)

        # ذمم: 1100=100k + 1101=200k + 1121=30k = 330k، إيرادات 330k.
        self._post([("1100", "100000", 0), ("4000", 0, "100000")])
        self._post([("1101", "200000", 0), ("4000", 0, "200000")])
        self._post([("1121", "30000", 0), ("4000", 0, "30000")])
        # مخزون 1200=150k مقابل موردين 2000=50k + 2001=100k.
        self._post([("1200", "150000", 0), ("2000", 0, "50000"), ("2001", 0, "100000")])
        # مخزون فرعي 1201=150k مقابل 2002=50k + خصوم مخصصة 2400=100k.
        self._post([("1201", "150000", 0), ("2002", 0, "50000"), ("2400", 0, "100000")])
        # تكلفة بضاعة 100k من المخزون الجذري: مخزون صافٍ 200k.
        self._post([("5000", "100000", 0), ("1200", 0, "100000")])

        result = financial_ratios(self.company, self.date_from, self.date_to, 2025)
        components = result["components"]
        ratios = {r["key"]: r for r in result["ratios"]}

        self.assertEqual(Decimal(components["receivables"]), Decimal("330000.00"))
        self.assertEqual(Decimal(components["payables"]), Decimal("200000.00"))
        self.assertEqual(Decimal(components["inventory"]), Decimal("200000.00"))
        self.assertEqual(Decimal(components["current_liabilities"]), Decimal("300000.00"))
        self.assertEqual(Decimal(components["current_assets"]), Decimal("530000.00"))

        # 31 يومًا: تحصيل 330/330، مخزون 200/100، سداد 200/300.
        # مقام السداد هو المشتريات (تكلفة 100 + مخزون آخر 200 - أول 0 =
        # 300 = مشتريات الفترة فعلاً) لا تكلفة المبيعات 100.
        self.assertEqual(ratios["receivables_days"]["value"], "31.0000")
        self.assertEqual(ratios["inventory_days"]["value"], "62.0000")
        self.assertEqual(ratios["payables_days"]["value"], "20.6667")
        self.assertEqual(ratios["current_ratio"]["value"], "1.7667")
        self.assertEqual(ratios["quick_ratio"]["value"], "1.1000")

        # المكوّنات تطابق الميزانية: أصول 530k = خصوم 300k + حقوق 230k.
        sheet = balance_sheet(self.company, self.date_to)
        self.assertTrue(sheet["balanced"])
        self.assertEqual(Decimal(components["total_assets"]), Decimal(sheet["assets"]))
        self.assertEqual(Decimal(components["current_liabilities"]), Decimal(sheet["liabilities"]))
        self.assertEqual(Decimal(components["total_liabilities"]), Decimal(sheet["liabilities"]))
        self.assertEqual(Decimal(components["total_equity"]), Decimal(sheet["total_equity"]))
