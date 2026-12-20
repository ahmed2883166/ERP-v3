"""شراء أصل بجزء نقدي وجزء آجل: الشريحة تُنشأ حتى مع وجود نقدية (بند #٤، ٢٠ ديسمبر ٢٠٢٦).

العيب: شريحة أصل الرصيد كانت تُنشأ فقط في قيد **بلا** نقدية، فشراء أصل
ثابت 100,000 (40,000 نقدًا + 60,000 على الحساب) كان يُنتج:
استثمارية −100,000 + تشغيلية **+60,000** من سطر المورد في قيد الشراء نفسه،
ثم تشغيلية −60,000 عند السداد — رقم صحيح في الإجمالي وقسمان ملوّثان.

القاعدة الآن: الجزء الآجل شريحة بقسم مقابله (استثمارية لشراء أصل ثابت)،
ولا يُنتج قيد الشراء تدفقًا تشغيليًا مقابل نشأة الالتزام.
"""

import datetime

from django.test import TestCase

from accounting.services import post_journal
from core.services import create_fiscal_year
from purchasing.tests import make_company
from reports.services import cash_flow


class CashFlowPartialCreditAssetTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.year = datetime.date.today().year
        create_fiscal_year(self.company, self.year)
        self.jan_to = datetime.date(self.year, 1, 31)
        # رأس مال نقدي افتتاحي خارج فترة القياس حتى لا تختلط الأقسام.
        self._post(datetime.date(self.year, 1, 1), [("1000", "200000", 0), ("3000", 0, "200000")])

    def _post(self, day, lines):
        return post_journal(
            company=self.company,
            entry_date=day,
            description="قيد اختبار",
            lines=[{"account": code, "debit": d, "credit": c} for code, d, c in lines],
            created_by=self.user,
        )

    def _flow(self):
        return cash_flow(self.company, datetime.date(self.year, 1, 2), self.jan_to)

    def test_asset_purchase_part_cash_part_credit_has_no_operating_flow(self):
        self._post(datetime.date(self.year, 1, 10), [("1400", "100000", 0), ("1000", 0, "40000"), ("2000", 0, "60000")])
        result = self._flow()
        self.assertEqual(result["investing"]["net"], "-40000.00")
        self.assertEqual(result["operating"]["net"], "0.00")
        self.assertEqual(result["financing"]["net"], "0.00")
        self.assertEqual(result["net_cash_flow"], "-40000.00")
        self.assertEqual(result["check_difference"], "0.00")

    def test_paying_the_credit_part_later_is_investing(self):
        self._post(datetime.date(self.year, 1, 10), [("1400", "100000", 0), ("1000", 0, "40000"), ("2000", 0, "60000")])
        self._post(datetime.date(self.year, 1, 20), [("2000", "60000", 0), ("1000", 0, "60000")])
        result = self._flow()
        self.assertEqual(result["investing"]["net"], "-100000.00")
        self.assertEqual(result["operating"]["net"], "0.00")
        self.assertEqual(result["net_cash_flow"], "-100000.00")
        self.assertEqual(result["check_difference"], "0.00")

    def test_inventory_purchase_part_cash_part_credit_stays_operating(self):
        self._post(datetime.date(self.year, 1, 10), [("1200", "100000", 0), ("1000", 0, "40000"), ("2000", 0, "60000")])
        self._post(datetime.date(self.year, 1, 20), [("2000", "60000", 0), ("1000", 0, "60000")])
        result = self._flow()
        self.assertEqual(result["operating"]["net"], "-100000.00")
        self.assertEqual(result["investing"]["net"], "0.00")
        self.assertEqual(result["check_difference"], "0.00")

    def test_fully_cash_asset_purchase_unchanged(self):
        self._post(datetime.date(self.year, 1, 10), [("1400", "100000", 0), ("1000", 0, "100000")])
        result = self._flow()
        self.assertEqual(result["investing"]["net"], "-100000.00")
        self.assertEqual(result["operating"]["net"], "0.00")
        self.assertEqual(result["check_difference"], "0.00")

    def test_mixed_asset_and_inventory_partial_credit_splits_by_counterpart(self):
        # أصل 80,000 + مخزون 20,000، منها 40,000 نقدًا و60,000 على الحساب:
        # الشراء 80% استثماري و20% تشغيلي، والسداد يتبع الأوزان نفسها.
        self._post(
            datetime.date(self.year, 1, 10),
            [("1400", "80000", 0), ("1200", "20000", 0), ("1000", 0, "40000"), ("2000", 0, "60000")],
        )
        purchase = self._flow()
        self.assertEqual(purchase["investing"]["net"], "-32000.00")
        self.assertEqual(purchase["operating"]["net"], "-8000.00")
        self.assertEqual(purchase["check_difference"], "0.00")
        self._post(datetime.date(self.year, 1, 20), [("2000", "60000", 0), ("1000", 0, "60000")])
        paid = self._flow()
        self.assertEqual(paid["investing"]["net"], "-80000.00")
        self.assertEqual(paid["operating"]["net"], "-20000.00")
        self.assertEqual(paid["check_difference"], "0.00")

    def test_credit_only_asset_purchase_still_investing(self):
        # السلوك القديم محفوظ: أصل آجل بلا نقدية ثم سداد.
        self._post(datetime.date(self.year, 1, 10), [("1400", "8000", 0), ("2000", 0, "8000")])
        self._post(datetime.date(self.year, 1, 20), [("2000", "8000", 0), ("1000", 0, "8000")])
        result = self._flow()
        self.assertEqual(result["investing"]["net"], "-8000.00")
        self.assertEqual(result["operating"]["net"], "0.00")
        self.assertEqual(result["check_difference"], "0.00")
