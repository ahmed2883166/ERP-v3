"""fixes29: حراسة مصروف صندوق النثريات — رصيد تاريخ المصروف، والمبلغ، ومرجع الإيصال.

1) فحص كفاية الرصيد كان على رصيد اليوم لا رصيد تاريخ المصروف، فمصروف
   مؤرخ قبل إعادة تعبئة لاحقة يمر ويترك رصيد تاريخه سالبًا، والتاريخ
   المستقبلي كان مقبولًا.
2) `_money` كان يقبل NaN وInfinity (Decimal يقبلها ثم ترمي أول مقارنة
   InvalidOperation → 500) وأكثر من منزلتين عشريتين (تقريب صامت).
3) مرجع الإيصال كان يقبل التكرار داخل الصندوق، فيُسجَّل نفس المصروف مرتين.
"""

import datetime
from decimal import Decimal

from petty_cash.models import PettyCashExpense
from petty_cash.tests import PettyCashTestBase


class PettyCashExpenseDateBalanceTests(PettyCashTestBase):
    def test_expense_before_funding_refused(self):
        fund = self._create_fund(funding="10000")
        resp = self._expense(fund["id"], amount="500", date="2026-01-01")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(PettyCashExpense.objects.count(), 0)

    def test_future_dated_expense_refused(self):
        fund = self._create_fund(funding="10000")
        tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        resp = self._expense(fund["id"], amount="500", date=tomorrow)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(PettyCashExpense.objects.count(), 0)

    def test_balance_is_checked_as_of_expense_date_not_today(self):
        # تمويل 10,000 (05 يناير) → مصروف 10,000 (10 يناير) → إعادة تعبئة
        # 10,000 (20 يناير) → رصيد اليوم 10,000، لكن رصيد 10 يناير صفر،
        # فمصروف 9,000 بتاريخ 10 يناير كان يمر قبل الإصلاح.
        fund = self._create_fund(funding="10000")
        first = self._expense(fund["id"], amount="10000", date="2026-01-10")
        self.assertEqual(first.status_code, 201, first.content)
        settlement = self._settle(fund["id"], date="2026-01-20")
        self.assertEqual(settlement.status_code, 201, settlement.content)

        resp = self._expense(fund["id"], amount="9000", date="2026-01-10")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(PettyCashExpense.objects.count(), 1)

    def test_expense_within_date_balance_allowed(self):
        fund = self._create_fund(funding="10000")
        resp = self._expense(fund["id"], amount="3000", date="2026-01-10")
        self.assertEqual(resp.status_code, 201, resp.content)


class PettyCashMoneyValidationTests(PettyCashTestBase):
    def setUp(self):
        super().setUp()
        self.fund = self._create_fund(funding="10000")

    def test_nan_amount_refused(self):
        resp = self._expense(self.fund["id"], amount="NaN")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_infinite_amount_refused(self):
        resp = self._expense(self.fund["id"], amount="Infinity")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_three_decimal_amount_refused(self):
        resp = self._expense(self.fund["id"], amount="100.005")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_two_decimal_amount_allowed(self):
        resp = self._expense(self.fund["id"], amount="100.25")
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_settlement_amount_validated_too(self):
        # نفس التحقق يغطي التسوية (إعادة التعبئة) لأنها تمر بـ_money.
        resp = self._settle(self.fund["id"], amount="NaN")
        self.assertEqual(resp.status_code, 400, resp.content)


class PettyCashReceiptRefTests(PettyCashTestBase):
    def test_duplicate_receipt_ref_in_same_fund_refused(self):
        fund = self._create_fund(funding="10000")
        first = self._expense(fund["id"], amount="100", receipt="R-1")
        self.assertEqual(first.status_code, 201, first.content)
        second = self._expense(fund["id"], amount="100", receipt="R-1")
        self.assertEqual(second.status_code, 400, second.content)
        self.assertEqual(PettyCashExpense.objects.filter(receipt_ref="R-1").count(), 1)

    def test_same_receipt_ref_in_another_fund_allowed(self):
        first_fund = self._create_fund(funding="10000", code="PC-01")
        second_fund = self._create_fund(funding="10000", code="PC-02")
        first = self._expense(first_fund["id"], amount="100", receipt="R-9")
        self.assertEqual(first.status_code, 201, first.content)
        second = self._expense(second_fund["id"], amount="100", receipt="R-9")
        self.assertEqual(second.status_code, 201, second.content)

    def test_distinct_receipt_refs_allowed(self):
        fund = self._create_fund(funding="10000")
        for ref in ("A-1", "A-2"):
            resp = self._expense(fund["id"], amount="100", receipt=ref)
            self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(PettyCashExpense.objects.count(), 2)
        self.assertEqual(Decimal(PettyCashExpense.objects.count()), Decimal("2"))

    def test_reversed_expense_receipt_can_be_entered_again(self):
        # محاسب عكس مصروفًا خطأً: إعادة إدخاله بنفس مرجع الإيصال مسموحة.
        fund = self._create_fund(funding="10000")
        first = self._expense(fund["id"], amount="100", receipt="R-2")
        self.assertEqual(first.status_code, 201, first.content)
        reversed_resp = self.client.post(f"/api/petty_cash/expenses/{first.data['id']}/reverse/", {}, format="json")
        self.assertEqual(reversed_resp.status_code, 200, reversed_resp.content)

        again = self._expense(fund["id"], amount="100", receipt="R-2")
        self.assertEqual(again.status_code, 201, again.content)
        self.assertEqual(PettyCashExpense.objects.filter(receipt_ref="R-2").count(), 2)
        self.assertEqual(PettyCashExpense.objects.filter(receipt_ref="R-2", status="POSTED").count(), 1)

    def test_partial_constraint_ignores_reversed_rows_only(self):
        fund = self._create_fund(funding="10000")
        first = self._expense(fund["id"], amount="100", receipt="R-3")
        self.assertEqual(first.status_code, 201, first.content)
        PettyCashExpense.objects.filter(pk=first.data["id"]).update(status=PettyCashExpense.Status.REVERSED)
        # صف معكوس بنفس المرجع + صف قائم جديد: يمر على مستوى قاعدة البيانات.
        second = self._expense(fund["id"], amount="100", receipt="R-3")
        self.assertEqual(second.status_code, 201, second.content)
        # صفان قائمان بنفس المرجع: القيد الجزئي يمنعهما.
        from django.db import IntegrityError, transaction

        with self.assertRaises(IntegrityError), transaction.atomic():
            PettyCashExpense.objects.create(
                fund_id=fund["id"],
                company=self.company,
                expense_date=datetime.date(2026, 1, 12),
                description="مكرر",
                expense_account_id=PettyCashExpense.objects.get(pk=second.data["id"]).expense_account_id,
                amount=Decimal("100"),
                receipt_ref="R-3",
                status=PettyCashExpense.Status.POSTED,
            )
