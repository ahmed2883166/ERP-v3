"""مؤشر «إيراد الشهر» في اللوحة = إيراد النشاط، مطابق لقائمة الدخل.

العيب (مراجعة أحمد): اللوحة كانت تجمع كل حساب مصنّف «إيراد» في الشجرة،
وفائض الجرد يُعترف به على 4200 (إيراد آخر) — فمبيعات 100,000 وفائض 5,000
تُظهر المؤشر 105,000 وقائمة الدخل 100,000.

القاعدة الآن: تصنيف إيراد النشاط في دالة واحدة (`activity_revenue_codes`)
يستخدمها التقريران، والإيراد الآخر يُعرض منفصلًا ويدخل صافي الشهر وحده.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_or_create_account, post_journal
from reports.services import activity_revenue_codes, dashboard_summary, income_statement, monthly_income_totals
from reports.tests import make_company


class DashboardRevenueMatchesIncomeStatementTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.month_start = self.today.replace(day=1)

    def _post(self, source_type, code, amount, debit_code="1100"):
        post_journal(
            company=self.company,
            entry_date=self.today,
            description=f"{source_type} {code}",
            lines=[
                {"account": get_or_create_account(self.company, debit_code), "debit": amount, "credit": 0},
                {"account": get_or_create_account(self.company, code), "debit": 0, "credit": amount},
            ],
            source_type=source_type,
            source_id=f"{source_type}-{code}-{amount}",
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def test_month_revenue_excludes_stock_surplus(self):
        """مبيعات 100,000 + فائض جرد 5,000 ⇒ المؤشر 100,000 مطابق للقائمة."""
        self._post("sales_invoice", "4000", Decimal("100000"))
        self._post("stock_adjustment", "4200", Decimal("5000"), debit_code="1200")

        payload = dashboard_summary(self.company)
        statement = income_statement(self.company, self.month_start, self.today)

        self.assertEqual(Decimal(payload["month_revenue"]), Decimal("100000.00"))
        self.assertEqual(Decimal(statement["activity_revenue"]), Decimal("100000.00"))
        self.assertEqual(Decimal(payload["month_revenue"]), Decimal(statement["activity_revenue"]))
        # الإيراد الآخر لا يختفي: يظهر منفصلًا ويدخل صافي الشهر كما في القائمة.
        self.assertEqual(Decimal(payload["month_other_revenue"]), Decimal("5000.00"))
        self.assertEqual(
            Decimal(payload["month_net"]),
            Decimal(statement["net_income"]),
            "صافي الشهر يجب أن يطابق صافي قائمة الدخل",
        )

    def test_chart_revenue_uses_activity_revenue(self):
        self._post("sales_invoice", "4000", Decimal("80000"))
        self._post("stock_adjustment", "4200", Decimal("3000"), debit_code="1200")
        payload = dashboard_summary(self.company)
        current = payload["chart"][-1]
        self.assertEqual(Decimal(current["revenue"]), Decimal("80000.00"))

    def test_activity_codes_exclude_non_operating_revenue(self):
        codes = activity_revenue_codes(self.company, present_codes={"4000", "4200", "4210"})
        self.assertIn("4000", codes)
        self.assertNotIn("4200", codes, "فائض الجرد ليس إيراد نشاط")
        self.assertNotIn("4210", codes, "أرباح بيع أصول ليست إيراد نشاط")

    def test_monthly_totals_keep_other_revenue_separate(self):
        self._post("sales_invoice", "4000", Decimal("1000"))
        self._post("stock_adjustment", "4200", Decimal("200"), debit_code="1200")
        key = self.today.strftime("%Y-%m")
        totals = monthly_income_totals(self.company, self.month_start, self.today)
        self.assertEqual(Decimal(totals[key]["revenue"]), Decimal("1000.00"))
        self.assertEqual(Decimal(totals[key]["other_revenue"]), Decimal("200.00"))
