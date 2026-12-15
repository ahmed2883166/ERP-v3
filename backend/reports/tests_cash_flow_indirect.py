"""قائمة التدفقات النقدية بالطريقة غير المباشرة: دورة كاملة، مطابقة، وفرق."""

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounting.services import post_journal, seed_default_chart
from core.services import create_company_with_setup

from .services import cash_flow, cash_flow_indirect


class CashFlowIndirectTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة التدفقات غير المباشرة")
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.today = timezone.localdate()
        self.counter = 0

    def _entry(self, lines):
        from accounting.services import get_account

        self.counter += 1
        return post_journal(
            company=self.company,
            entry_date=self.today,
            description=f"قيد اختبار {self.counter}",
            lines=[
                {"account": get_account(self.company, code), "debit": Decimal(debit), "credit": Decimal(credit)}
                for code, debit, credit in lines
            ],
            source_type="test",
            source_id=f"cfi-{self.counter}",
            branch=self.branch,
        )

    def _full_cycle(self):
        # تحصيل نقدي من عميل: 1000 نقدية / 4000 إيراد
        self._entry([("1000", "1000", "0"), ("4000", "0", "1000")])
        # شراء مخزون نقدًا: 1200 / 1000
        self._entry([("1200", "400", "0"), ("1000", "0", "400")])
        # إهلاك: 6400 / 1410
        self._entry([("6400", "100", "0"), ("1410", "0", "100")])
        # تخفيض مخزون لصافي القيمة البيعية: 5200 / 1200
        self._entry([("5200", "50", "0"), ("1200", "0", "50")])
        # بيع آجل: 1100 / 4000
        self._entry([("1100", "200", "0"), ("4000", "0", "200")])
        # شراء آجل: 1200 / 2000
        self._entry([("1200", "300", "0"), ("2000", "0", "300")])

    def test_full_cycle_numbers(self):
        self._full_cycle()
        payload = cash_flow_indirect(self.company, self.today, self.today, branch=self.branch)
        self.assertEqual(Decimal(payload["net_income"]), Decimal("1050.00"))
        adjustments = {row["key"]: Decimal(row["amount"]) for row in payload["adjustments"]}
        self.assertEqual(adjustments["depreciation"], Decimal("100.00"))
        self.assertEqual(adjustments["nrv_write_down"], Decimal("50.00"))
        self.assertEqual(adjustments["fx_differences"], Decimal("0.00"))
        self.assertEqual(adjustments["asset_disposal"], Decimal("0.00"))
        working = {row["key"]: Decimal(row["amount"]) for row in payload["working_capital"]}
        self.assertEqual(working["receivables"], Decimal("-200.00"))
        # مخزون: 650 رصيدًا − 50 تخفيض NRV مستبعد ← تغير نقدي 700
        self.assertEqual(working["inventory"], Decimal("-700.00"))
        self.assertEqual(working["payables"], Decimal("300.00"))
        self.assertEqual(Decimal(payload["operating"]["net"]), Decimal("600.00"))

    def test_both_methods_reconcile(self):
        self._full_cycle()
        indirect = cash_flow_indirect(self.company, self.today, self.today, branch=self.branch)
        direct = cash_flow(self.company, self.today, self.today, branch=self.branch)
        self.assertEqual(indirect["net_cash_flow"], direct["net_cash_flow"])
        self.assertEqual(indirect["direct_net_cash_flow"], direct["net_cash_flow"])
        self.assertEqual(Decimal(indirect["difference"]), Decimal("0.00"))
        self.assertTrue(indirect["reconciles"])
        # رصيد أول + صافي = رصيد آخر — نفس تحقق القائمة المباشرة.
        self.assertEqual(
            Decimal(indirect["opening_cash"]) + Decimal(indirect["net_cash_flow"]),
            Decimal(indirect["closing_cash"]),
        )

    def test_unclassified_difference_is_shown_not_hidden(self):
        self._full_cycle()
        # حركة نقدية مقابل حساب احتياطي إعادة تقييم: ليست تشغيلية ولا استثمارية
        # ولا تمويلية ولا تغير رأس مال عامل — يجب أن تظهر كفرق غير مصنف.
        self._entry([("1000", "500", "0"), ("3210", "0", "500")])
        payload = cash_flow_indirect(self.company, self.today, self.today, branch=self.branch)
        self.assertEqual(Decimal(payload["unclassified"]), Decimal("500.00"))
        self.assertEqual(Decimal(payload["difference"]), Decimal("500.00"))
        self.assertFalse(payload["reconciles"])
        # المجموعان يبقيان متساويين: الفرق داخل القائمة نفسها.
        self.assertEqual(payload["net_cash_flow"], payload["direct_net_cash_flow"])
