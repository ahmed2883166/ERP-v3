"""التدفق غير المباشر مع مساهمة رأس مال غير نقدية (بند متوسط — موديول التقارير).

مراجعة ٢٦ ديسمبر: قيد مخزون 10,000 مقابل رأس مال 3000 (بلا نقد) كان يظهر
كالتالي: تغير رأس المال العامل −10,000 (زيادة المخزون)، والمساهمة غير النقدية
لا تظهر في التمويل لأنها بلا نقد، فيخرج `unclassified = 10,000` و
`reconciles = false`، و`unclassified_accounts` فارغة لأنها لا تقرأ حسابات
حقوق الملكية. فيظن المحاسب أن في خلل نقدية وهو تصنيف حركة غير نقدية.

المطلوب: الحركة غير النقدية المقابلة لحقوق الملكية تُستبعد من تسويات رأس
المال العامل، وتُعرض صراحة في `non_cash_movements`، فيطابق غير المباشر
المباشر (تغير النقدية صفر) بلا فرق.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal, seed_default_chart
from core.test_support import open_rollover_periods
from core.services import create_company_with_setup

from .services import cash_flow, cash_flow_indirect


class NonCashEquityCashFlowTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة مساهمة غير نقدية")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.today = datetime.date.today()
        self.counter = 0

    def _entry(self, lines, source_type="test"):
        self.counter += 1
        return post_journal(
            company=self.company,
            entry_date=self.today,
            description=f"قيد {self.counter}",
            lines=[
                {"account": get_account(self.company, code), "debit": Decimal(debit), "credit": Decimal(credit)}
                for code, debit, credit in lines
            ],
            source_type=source_type,
            source_id=f"nc-{self.counter}",
            branch=self.branch,
        )

    def _payload(self):
        return cash_flow_indirect(self.company, self.today, self.today, branch=self.branch)

    def test_non_cash_capital_contribution_reconciles(self):
        self._entry([("1200", "10000", "0"), ("3000", "0", "10000")], source_type="opening_stock")

        payload = self._payload()
        self.assertEqual(Decimal(payload["unclassified"]), Decimal("0"), "مساهمة عينية ليست فرقًا نقديًا")
        self.assertTrue(payload["reconciles"])
        self.assertEqual(Decimal(payload["operating"]["net"]), Decimal("0"), "لا تدفق تشغيلي وهمي من المخزون")
        self.assertEqual(Decimal(payload["net_cash_flow"]), Decimal("0"))
        self.assertEqual(
            Decimal(payload["net_cash_flow"]),
            Decimal(cash_flow(self.company, self.today, self.today, branch=self.branch)["net_cash_flow"]),
        )
        self.assertEqual(
            [(row["code"], row["amount"]) for row in payload["non_cash_movements"]],
            [("3000", "10000.00")],
            "الحركة غير النقدية تُعرض صراحة بلا احتسابها في القائمة",
        )

    def test_cash_capital_contribution_stays_financing(self):
        self._entry([("1000", "10000", "0"), ("3000", "0", "10000")])

        payload = self._payload()
        self.assertTrue(payload["reconciles"])
        self.assertEqual(Decimal(payload["financing"]["net"]), Decimal("10000.00"))
        self.assertEqual(Decimal(payload["net_cash_flow"]), Decimal("10000.00"))
        self.assertEqual(payload["non_cash_movements"], [], "مساهمة نقدية ليست استبعادًا")
