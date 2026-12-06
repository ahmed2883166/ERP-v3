"""fixes11c بند 11 — جرد الصندوق يقارن بالرصيد كما في تاريخ الجرد.

صندوق 8000 في 10 يناير، صُرف 2000 في 15 يناير: جرد مؤرخ
10 يناير بمعدود 8000 فرقه صفر (كان يقارن بـ 6000 فينشأ
فرق وهمي +2000 ويُرحَّل قيد بتاريخ سابق).
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from petty_cash.models import PettyCashFund
from petty_cash.services import add_expense, count_fund, create_fund, settle_fund
from petty_cash.tests import PettyCashTestBase, gl_balance


class CountAsOfDateTests(PettyCashTestBase):
    def _fund_8000(self):
        return create_fund(
            company=self.company,
            name="صندوق المكتب",
            code="PC-ASOF",
            custodian=self.emp,
            approved_amount=Decimal("10000"),
            initial_funding_amount=Decimal("8000"),
            funding_treasury_account=self.cash,
            funding_date=datetime.date(2027, 1, 5),
            created_by=self.user,
        )

    def test_count_before_later_expense_compares_as_of_balance(self):
        fund = self._fund_8000()
        add_expense(
            fund,
            expense_account=get_account(self.company, "6000"),
            amount=Decimal("2000"),
            description="قرطاسية",
            receipt_ref="إيصال 1",
            expense_date=datetime.date(2027, 1, 15),
            created_by=self.user,
        )
        fund.refresh_from_db()
        self.assertEqual(fund.current_balance, Decimal("6000"))
        self.assertEqual(fund.balance_as_of(datetime.date(2027, 1, 10)), Decimal("8000"))
        count = count_fund(
            fund,
            counted_amount=Decimal("8000"),
            count_date=datetime.date(2027, 1, 10),
            created_by=self.user,
        )
        self.assertEqual(count.expected_amount, Decimal("8000"))
        self.assertEqual(count.difference, Decimal("0"))
        self.assertIsNone(count.adjustment_journal)
        # لا قيد فرق وهمي: 1020 يبقى 6000 كما هو بعد مصروف 15 يناير.
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("6000"))

    def test_count_after_settlement_and_expense_as_of(self):
        fund = self._fund_8000()
        add_expense(
            fund,
            expense_account=get_account(self.company, "6000"),
            amount=Decimal("2000"),
            description="قرطاسية",
            receipt_ref="إيصال 1",
            expense_date=datetime.date(2027, 1, 15),
            created_by=self.user,
        )
        settle_fund(
            fund,
            replenishment_amount=Decimal("2000"),
            treasury_account=self.cash,
            settlement_date=datetime.date(2027, 1, 20),
            created_by=self.user,
        )
        fund = PettyCashFund.objects.get(pk=fund.pk)
        # 16 يناير: 8000 − 2000 = 6000 (التسوية لم تحدث بعد).
        self.assertEqual(fund.balance_as_of(datetime.date(2027, 1, 16)), Decimal("6000"))
        # 21 يناير: 6000 + 2000 = 8000.
        self.assertEqual(fund.balance_as_of(datetime.date(2027, 1, 21)), Decimal("8000"))
        count = count_fund(
            fund,
            counted_amount=Decimal("5900"),
            count_date=datetime.date(2027, 1, 16),
            created_by=self.user,
        )
        self.assertEqual(count.expected_amount, Decimal("6000"))
        self.assertEqual(count.difference, Decimal("-100"))
