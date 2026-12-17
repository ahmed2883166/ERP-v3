"""توزيع التدفقات النقدية لقيد مختلط بتدفقاته الحقيقية (بند 1/20).

قبل الإصلاح كان القيد يُصنَّف بأوزان إجمالية لكل قسم ثم تُوزَّع على صافي
سطور النقد، فقيد واحد فيه إيراد داخل ومصروف وأصل خارج كان يخرج بقسم
استثماري صفري أو بإشارة مقلوبة.
"""

import datetime

from django.test import TestCase

from core.services import create_fiscal_year
from purchasing.tests import make_company
from reports.services import cash_flow


class CashFlowMixedEntryTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.year = datetime.date.today().year
        create_fiscal_year(self.company, self.year)
        self.jan_to = datetime.date(self.year, 1, 31)
        # رأس مال نقدي افتتاحي في ١ يناير خارج فترة القياس.
        self._post(datetime.date(self.year, 1, 1), [("1000", "100000", 0), ("3000", 0, "100000")])

    def _post(self, day, lines):
        from accounting.services import post_journal

        return post_journal(
            company=self.company,
            entry_date=day,
            description="قيد مختلط",
            lines=[{"account": code, "debit": debit, "credit": credit} for code, debit, credit in lines],
            created_by=self.user,
        )

    def test_mixed_entry_splits_by_actual_flows(self):
        # قيد واحد: تحصيل إيراد 1,000 داخل، مصروف 600 خارج، أصل ثابت 400 خارج.
        self._post(
            datetime.date(self.year, 1, 10),
            [
                ("1000", "1000", 0),
                ("6100", "600", 0),
                ("1400", "400", 0),
                ("4000", 0, "1000"),
                ("1000", 0, "1000"),
            ],
        )
        result = cash_flow(self.company, datetime.date(self.year, 1, 2), self.jan_to)

        self.assertEqual(result["operating"]["inflows"], "1000.00")
        self.assertEqual(result["operating"]["outflows"], "600.00")
        self.assertEqual(result["operating"]["net"], "400.00")
        self.assertEqual(result["investing"]["outflows"], "400.00")
        self.assertEqual(result["investing"]["net"], "-400.00")
        self.assertEqual(result["financing"]["net"], "0.00")
        self.assertEqual(result["net_cash_flow"], "0.00")
        self.assertEqual(result["check_difference"], "0.00")
