"""اختبارات قائمة التغيرات في حقوق الملكية.

سيناريو محسوب يدويًا: رأس مال + رصيد افتتاحي قبل الفترة، ربح سنة
سابقة أُقفل في الأرباح المرحلة (3200)، ثم داخل الفترة زيادة رأس مال،
احتياطي إعادة تقييم (3210)، توزيع من الأرباح المرحلة، احتياطي مخصص،
وربح فترة — تُفحص القائمة قبل إقفال ربح الفترة وبعده، وفي الحالتين
أول الفترة + الحركة = آخر الفترة لكل مكوّن، والإجمالي = إجمالي
حقوق الملكية في الميزانية في تاريخ نهاية الفترة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.closing import close_fiscal_year
from accounting.models import ChartOfAccount
from accounting.services import post_journal
from core.services import create_fiscal_year
from purchasing.tests import make_company
from reports.services import balance_sheet, equity_statement


class EquityStatementTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy24 = create_fiscal_year(self.company, 2024)
        self.fy25 = create_fiscal_year(self.company, 2025)
        self.date_from = datetime.date(2025, 1, 1)
        self.date_to = datetime.date(2025, 12, 31)

    def _post(self, entry_date, debit_code, credit_code, amount, branch=None):
        return post_journal(
            company=self.company,
            entry_date=entry_date,
            description="قيد اختبار قائمة التغيرات في حقوق الملكية",
            lines=[
                {"account": debit_code, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": credit_code, "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            created_by=self.user,
            branch=branch,
            confirm_negative_treasury=True,
        )

    def _scenario_before_2025_closing(self):
        # قبل الفترة (2024): رأس مال 100000 + رصيد افتتاحي 20000،
        # وربح 20000 (إيراد 30000 − مصروف 10000) يُقفل في 3200.
        d = datetime.date(2024, 6, 15)
        self._post(d, "1000", "3000", "100000")
        self._post(d, "1000", "3100", "20000")
        self._post(d, "1000", "4000", "30000")
        self._post(d, "6000", "1000", "10000")
        close_fiscal_year(self.company, self.fy24, user=self.user)
        # داخل الفترة (2025): زيادة رأس مال 50000، إعادة تقييم 15000،
        # توزيع 5000 من الأرباح المرحلة، احتياطي مخصص 3000 (3300)،
        # وربح فترة 25000 (إيراد 40000 − مصروف 15000) غير مقفل بعد.
        ChartOfAccount.objects.create(
            company=self.company, code="3300", name_ar="احتياطي مخصص", kind=ChartOfAccount.Kind.EQUITY
        )
        d = datetime.date(2025, 6, 15)
        self._post(d, "1000", "3000", "50000")
        self._post(d, "1400", "3210", "15000")
        self._post(d, "3200", "1000", "5000")
        self._post(d, "1000", "3300", "3000")
        self._post(d, "1000", "4000", "40000")
        self._post(d, "6000", "1000", "15000")

    def _assert_identities(self, result, as_of):
        for component in result["components"]:
            self.assertEqual(
                Decimal(component["opening"]) + Decimal(component["movement_total"]),
                Decimal(component["closing"]),
                component,
            )
            self.assertEqual(
                sum(Decimal(v) for v in component["movements"].values()),
                Decimal(component["movement_total"]),
                component,
            )
        totals = result["totals"]
        self.assertEqual(
            Decimal(totals["opening"]) + Decimal(totals["movement_total"]),
            Decimal(totals["closing"]),
        )
        # الإجمالي يطابق الميزانية في تاريخ نهاية الفترة.
        bs = balance_sheet(self.company, as_of)
        self.assertEqual(Decimal(result["total_equity"]), Decimal(bs["total_equity"]))
        self.assertEqual(Decimal(result["check_difference"]), Decimal("0.00"))

    def test_statement_before_and_after_profit_closing(self):
        self._scenario_before_2025_closing()

        # قبل إقفال 2025: ربح الفترة في مكوّن «غير المقفل».
        result = equity_statement(self.company, self.date_from, self.date_to)
        by_key = {c["key"]: c for c in result["components"]}
        self.assertEqual(by_key["capital"]["codes"], ["3000"])
        self.assertEqual(by_key["retained_earnings"]["codes"], ["3200"])
        self.assertEqual(by_key["revaluation_reserve"]["codes"], ["3210"])
        self.assertEqual(by_key["other_equity"]["codes"], ["3300"])
        self.assertEqual(Decimal(by_key["capital"]["opening"]), Decimal("100000.00"))
        self.assertEqual(Decimal(by_key["capital"]["movements"]["capital_movements"]), Decimal("50000.00"))
        self.assertEqual(Decimal(by_key["capital"]["closing"]), Decimal("150000.00"))
        self.assertEqual(Decimal(by_key["opening_balance"]["opening"]), Decimal("20000.00"))
        self.assertEqual(Decimal(by_key["opening_balance"]["closing"]), Decimal("20000.00"))
        self.assertEqual(Decimal(by_key["retained_earnings"]["opening"]), Decimal("20000.00"))
        # بند ١٦: الخصم النقدي على 3200 صار سطر «توزيعات» مستقلًا.
        self.assertEqual(
            Decimal(by_key["retained_earnings"]["movements"]["distributions"]),
            Decimal("-5000.00"),
        )
        self.assertEqual(
            Decimal(by_key["retained_earnings"]["movements"]["other_movements"]),
            Decimal("0.00"),
        )
        self.assertEqual(Decimal(by_key["retained_earnings"]["closing"]), Decimal("15000.00"))
        self.assertEqual(
            Decimal(by_key["revaluation_reserve"]["movements"]["revaluation_movements"]),
            Decimal("15000.00"),
        )
        self.assertEqual(Decimal(by_key["revaluation_reserve"]["closing"]), Decimal("15000.00"))
        self.assertEqual(Decimal(by_key["other_equity"]["closing"]), Decimal("3000.00"))
        self.assertEqual(Decimal(by_key["current_profit"]["opening"]), Decimal("0.00"))
        self.assertEqual(Decimal(by_key["current_profit"]["movements"]["period_profit"]), Decimal("25000.00"))
        self.assertEqual(Decimal(by_key["current_profit"]["closing"]), Decimal("25000.00"))
        self.assertEqual(Decimal(result["totals"]["opening"]), Decimal("140000.00"))
        self.assertEqual(Decimal(result["total_equity"]), Decimal("228000.00"))
        self._assert_identities(result, self.date_to)

        # بعد إقفال 2025: الربح ينتقل من «غير المقفل» إلى 3200،
        # والإجمالي لا يتغير ويظل مطابقًا للميزانية.
        close_fiscal_year(self.company, self.fy25, user=self.user)
        result = equity_statement(self.company, self.date_from, self.date_to)
        by_key = {c["key"]: c for c in result["components"]}
        self.assertEqual(
            Decimal(by_key["retained_earnings"]["movements"]["profit_closing"]),
            Decimal("25000.00"),
        )
        self.assertEqual(Decimal(by_key["retained_earnings"]["movement_total"]), Decimal("20000.00"))
        self.assertEqual(Decimal(by_key["retained_earnings"]["closing"]), Decimal("40000.00"))
        self.assertEqual(Decimal(by_key["current_profit"]["movements"]["period_profit"]), Decimal("25000.00"))
        # الإقفال مفتاحان (بند ١٦): الربح غير المقفل يحمل خروجه في
        # profit_closing_out، والأرباح المرحلة تحمل دخوله في profit_closing.
        self.assertEqual(Decimal(by_key["current_profit"]["movements"]["profit_closing_out"]), Decimal("-25000.00"))
        self.assertEqual(Decimal(by_key["current_profit"]["closing"]), Decimal("0.00"))
        self.assertEqual(Decimal(result["totals"]["movement_total"]), Decimal("88000.00"))
        self.assertEqual(Decimal(result["total_equity"]), Decimal("228000.00"))
        self._assert_identities(result, self.date_to)

    def test_branch_scope_matches_branch_balance_sheet(self):
        # قيود بلا فرع تظهر في «كل الفروع» فقط؛ قائمة الفرع وميزانيته
        # بنطاق واحد فيتطابق إجمالاهما.
        self._post(datetime.date(2025, 3, 1), "1000", "3000", "70000")
        self._post(datetime.date(2025, 3, 2), "1000", "3000", "30000", branch=self.branch)
        self._post(datetime.date(2025, 3, 3), "1000", "4000", "9000", branch=self.branch)

        result = equity_statement(self.company, self.date_from, self.date_to, branch=self.branch)
        by_key = {c["key"]: c for c in result["components"]}
        self.assertEqual(Decimal(by_key["capital"]["closing"]), Decimal("30000.00"))
        self.assertEqual(Decimal(by_key["current_profit"]["closing"]), Decimal("9000.00"))
        self.assertEqual(Decimal(result["total_equity"]), Decimal("39000.00"))
        bs = balance_sheet(self.company, self.date_to, branch=self.branch)
        self.assertEqual(Decimal(result["total_equity"]), Decimal(bs["total_equity"]))
        self.assertEqual(Decimal(result["check_difference"]), Decimal("0.00"))

    def test_equity_statement_endpoint(self):
        self._scenario_before_2025_closing()
        resp = self.client.get(
            "/api/reports/equity-statement/",
            {
                "company": self.company.pk,
                "date_from": str(self.date_from),
                "date_to": str(self.date_to),
            },
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["total_equity"]), Decimal("228000.00"))
        self.assertEqual(Decimal(resp.data["check_difference"]), Decimal("0.00"))
        self.assertEqual(len(resp.data["components"]), 6)
