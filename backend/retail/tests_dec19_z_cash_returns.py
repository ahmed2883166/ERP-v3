"""تقرير Z: النقد الخارج من المرتجع هو `refund_cash_amount` لا إجماليه.

عيب مؤكد من أحمد: مرتجع ١٠٠٠ عليه خصم منبع ١٪ (١٠) والنقد الخارج ٩٩٠ كان
يُخصم من الدرج ١٠٠٠ ⇒ عجز وهمي ١٠ جنيهات في الوردية وفي Z. السجلات القديمة
(refund_cash_amount = NULL) تبقى على السلوك التاريخي بلا إعادة حساب رجعية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from retail.models import SalesReturn
from retail.services import z_report
from retail.tests import make_company


class ZReportCashReturnsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        from accounting.services import get_account
        from treasury.models import TreasuryAccount

        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="درج Z",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("0"),
        )

    def _posted_return(self, day, total, cash_out):
        return SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            return_date=day,
            status=SalesReturn.Status.POSTED,
            treasury_account=self.cash,
            total=Decimal(total),
            refund_cash_amount=None if cash_out is None else Decimal(cash_out),
        )

    def test_a_return_with_withholding_does_not_create_a_false_shortage(self):
        day = datetime.date(2027, 5, 10)
        self._posted_return(day, "1000", "990")
        report = z_report(company=self.company, branch=self.branch, report_date=day)
        self.assertEqual(Decimal(report["cash_returns"]), Decimal("990.00"))

    def test_legacy_rows_keep_the_historical_behaviour(self):
        day = datetime.date(2027, 5, 11)
        row = self._posted_return(day, "1000", None)
        self.assertIsNone(SalesReturn.objects.get(pk=row.pk).refund_cash_amount)
        report = z_report(company=self.company, branch=self.branch, report_date=day)
        self.assertEqual(Decimal(report["cash_returns"]), Decimal("1000.00"))
