"""بندان (٤٥) و(٤٦) من جرد ٢٠ ديسمبر — النثريات.

**بند ٤٥ — تجديد/جرد رجعي:** التسوية تحسب «ما يلزم» على رصيد اليوم، فتُرحَّل
بتاريخ أقدم من مصروفات لاحقة فترفع رصيد ذلك التاريخ فوق المبلغ المعتمد
(السقف يُكسر بأثر رجعي). والجرد المؤرخ قبل حركات لاحقة يخصم عجزه من الرصيد
اليوم أيضًا، فيصير 1020 دائنًا بلا نقد — رغم أن الصرف والإغلاق يرفضان
الرصيد السالب.

**بند ٤٦ — ردّ متبقي الإغلاق:** الحركة تُرحَّل بلا رابط يرجع للصندوق، فتُقرأ
«حركة يدوية» ويُعكسها شاشة الخزينة: يرجع 1020 مدينًا والصندوق مغلق ورصيده
صفر، فينفصل الحساب عن صندوقه بلا مسار إصلاح.
"""

import datetime
from decimal import Decimal

from treasury.services import reverse_treasury_transaction

from .models import PettyCashFund, PettyCashSettlement
from .tests import PettyCashTestBase, gl_balance


class BackdatedReplenishmentTests(PettyCashTestBase):
    """بند ٤٥ (أ): إعادة تعبئة رجعية لا تكسر سقف المبلغ المعتمد."""

    def _fund_with_expenses(self):
        fund_id = self._create_fund(approved="10000", funding="10000", date="2026-01-05")["id"]
        self.assertEqual(self._expense(fund_id, amount="6000", date="2026-01-06").status_code, 201)
        self.assertEqual(self._expense(fund_id, amount="3000", date="2026-01-20").status_code, 201)
        return fund_id

    def test_backdated_replenishment_above_needed_on_its_date_is_refused(self):
        fund_id = self._fund_with_expenses()
        # «ما يلزم» اليوم 9,000 (رصيد 1,000)، لكن رصيد 10 يناير 4,000
        # فلا يجوز أن يزيد على 6,000 في ذلك التاريخ.
        resp = self._settle(fund_id, amount="9000", date="2026-01-10")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("تتجاوز ما يلزم", str(resp.data))

    def test_default_replenishment_is_capped_to_its_own_date(self):
        fund_id = self._fund_with_expenses()
        resp = self._settle(fund_id, date="2026-01-10")
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement = PettyCashSettlement.objects.get(pk=resp.data["id"])
        self.assertEqual(settlement.replenishment_amount, Decimal("6000"))
        fund = PettyCashFund.objects.get(pk=fund_id)
        # السقف محفوظ في كل تاريخ: 10 يناير 10,000 واليوم 7,000.
        self.assertEqual(fund.balance_as_of(datetime.date(2026, 1, 10)), Decimal("10000"))
        self.assertEqual(fund.current_balance, Decimal("7000"))

    def test_replenishment_after_last_expense_still_fills_to_approved(self):
        fund_id = self._fund_with_expenses()
        resp = self._settle(fund_id, amount="9000", date="2026-01-25")
        self.assertEqual(resp.status_code, 201, resp.content)
        fund = PettyCashFund.objects.get(pk=fund_id)
        self.assertEqual(fund.current_balance, Decimal("10000"))


class BackdatedCountTests(PettyCashTestBase):
    """بند ٤٥ (ب): عجز جرد رجعي لا ينزل بالرصيد تحت الصفر."""

    def test_backdated_count_shortage_above_current_balance_is_refused(self):
        fund_id = self._create_fund(approved="10000", funding="10000", date="2026-01-05")["id"]
        self.assertEqual(self._expense(fund_id, amount="9000", date="2026-01-20").status_code, 201)
        # جرد 10 يناير: المتوقع 10,000 والمعدود 1,000 = عجز 9,000، والرصيد
        # اليوم 1,000 — العجز يخصم من الرصيد اليوم أيضًا فيصير −8,000.
        resp = self._count(fund_id, counted="1000", date="2026-01-10")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("أكبر من رصيد الصندوق الحالي", str(resp.data))
        fund = PettyCashFund.objects.get(pk=fund_id)
        self.assertEqual(fund.current_balance, Decimal("1000"))
        self.assertEqual(fund.counts.count(), 0)

    def test_backdated_count_shortage_within_balance_is_accepted(self):
        fund_id = self._create_fund(approved="10000", funding="10000", date="2026-01-05")["id"]
        self.assertEqual(self._expense(fund_id, amount="2000", date="2026-01-20").status_code, 201)
        # عجز 5,000 والرصيد اليوم 8,000 — يُقبل وينزل الرصيد إلى 3,000.
        resp = self._count(fund_id, counted="5000", date="2026-01-10")
        self.assertEqual(resp.status_code, 201, resp.content)
        fund = PettyCashFund.objects.get(pk=fund_id)
        self.assertEqual(fund.current_balance, Decimal("3000"))


class ClosingReturnLinkTests(PettyCashTestBase):
    """بند ٤٦: ردّ متبقي الإغلاق مربوط بالصندوق فلا يُعكس من شاشة الخزينة."""

    def _closed_fund(self):
        fund_id = self._create_fund(approved="10000", funding="10000", date="2026-01-05")["id"]
        self.assertEqual(self._expense(fund_id, amount="4000", date="2026-01-10").status_code, 201)
        resp = self.client.post(
            f"/api/petty_cash/funds/{fund_id}/close/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return PettyCashFund.objects.get(pk=fund_id)

    def test_closing_return_is_linked_to_the_fund(self):
        fund = self._closed_fund()
        self.assertIsNotNone(fund.closing_transaction_id)
        self.assertEqual(fund.closing_transaction.amount, Decimal("6000"))
        # 1020 صفر بعد الإغلاق: المتبقي عاد للخزينة.
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("0"))

    def test_closing_return_cannot_be_reversed_from_treasury_screen(self):
        fund = self._closed_fund()
        with self.assertRaisesMessage(ValueError, "حركة ناتجة عن مستند"):
            reverse_treasury_transaction(fund.closing_transaction, created_by=self.user)
        # الحساب ما زال مطابقًا للصندوق المغلق.
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("0"))
