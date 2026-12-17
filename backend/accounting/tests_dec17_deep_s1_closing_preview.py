"""البند ٦ من قسم ١: معاينة الإقفال تُظهر إجماليات غير متوازنة ظاهريًا.

السيناريو من التقرير: إيرادات 38,000 ومصروفات 23,500 — كانت المعاينة
تعرض مجموع مدين 38,000 ومجموع دائن 23,500 بلا سطر الأرباح المرحلة
(3200) الذي يوازن قيد الإقفال فعليًا (14,500 دائن).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import preview_close
from accounting.tests import make_company
from accounting.tests_closing import _pl_journal
from core.services import create_fiscal_year


class ClosingPreviewBalancesTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.fy = create_fiscal_year(self.company, 2024)

    def test_preview_totals_balance_with_retained_earnings_line(self):
        _pl_journal(self.company, datetime.date(2024, 6, 15), "38000", "23500")
        preview = preview_close(self.company, self.fy)
        self.assertEqual(Decimal(preview["net_profit"]), Decimal("14500"))
        self.assertEqual(Decimal(preview["total_debit"]), Decimal(preview["total_credit"]))
        self.assertEqual(Decimal(preview["total_debit"]), Decimal("38000"))
        retained = [line for line in preview["closing_lines"] if line["code"] == "3200"]
        self.assertEqual(len(retained), 1)
        self.assertTrue(retained[0]["balancing"])
        self.assertEqual(Decimal(retained[0]["credit"]), Decimal("14500"))
        self.assertEqual(Decimal(retained[0]["debit"]), Decimal("0"))
