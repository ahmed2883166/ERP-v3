"""بند ٨ من تحسينات البيع — الإقفال اليومي للخزينة.

الشاشة كانت تعدّ النقد فقط (جرد صندوق النثريات)؛ الخزينة نفسها (صندوق/
بنك) بلا إقفال يوم: لا رصيد افتتاحي معلن، ولا متوقع من الدفاتر، ولا فرق
موثّق بسببه، ولا قيد للعجز/الزيادة، ولا منع لحركة متأخرة تُكذّب إقفالًا
وقّعه المحاسب.

المثبَّت هنا:
- المتوقع من الأستاذ (افتتاحي + حركات اليوم + تحويلات + إعادة تقييم)،
  وأي أثر مباشر على حساب الدليل يظهر في «تسويات أخرى».
- الفرق يُرحَّل على 5790 فروقات جرد النقدية (عجز مدين / زيادة دائن)،
  وسبب الفرق إجباري.
- اليوم المقفول لا يقبل حركة بتاريخه أو أقدم إلا بعكس الإقفال.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from core.services import create_fiscal_year
from retail.tests import make_company
from treasury.daily_closing import (
    close_treasury_day,
    preview_treasury_day,
    reverse_treasury_daily_closing,
)
from treasury.models import TreasuryAccount, TreasuryDailyClosing, TreasuryTransaction
from treasury.services import post_treasury_opening, post_treasury_transaction


class DailyClosingBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.yesterday = self.today - datetime.timedelta(days=1)
        create_fiscal_year(self.company, self.today.year)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق الفرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("10000"),
        )
        # رصيد افتتاحي حقيقي في الأستاذ: بلا قيد افتتاحي يكون حساب 1000
        # الدفتري صفرًا فترفض بوابة الرصيد السالب عجز الإقفال، والاختبار
        # يصبح عن الفيكستشر لا عن الإقفال.
        post_treasury_opening(self.cash, user=self.user)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _receipt(self, amount, day=None):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal(amount),
            transaction_date=day or self.today,
            description="قبض اختبار",
            counterpart_account=get_account(self.company, "4100"),
            created_by=self.user,
            branch=self.branch,
        )

    def _payment(self, amount, day=None):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=Decimal(amount),
            transaction_date=day or self.today,
            description="صرف اختبار",
            counterpart_account=get_account(self.company, "6000"),
            created_by=self.user,
            branch=self.branch,
        )


class PreviewTests(DailyClosingBase):
    def test_preview_splits_the_day_movements(self):
        self._receipt("1000")
        self._payment("300")
        preview = preview_treasury_day(self.company, self.cash, self.today)
        self.assertEqual(Decimal(preview["opening_balance"]), Decimal("10000.00"))
        self.assertEqual(Decimal(preview["receipts_total"]), Decimal("1000.00"))
        self.assertEqual(Decimal(preview["payments_total"]), Decimal("300.00"))
        self.assertEqual(Decimal(preview["expected_balance"]), Decimal("10700.00"))
        self.assertFalse(preview["is_closed"])

    def test_components_add_up_to_the_expected_balance(self):
        # هوية الحساب: افتتاحي + قبض − صرف + تحويلات + فروق تقييم + تسويات
        # أخرى = المتوقع. «تسويات أخرى» تبقى صفرًا في يوم عادي، وأي تغيير
        # مباشر على الرصيد التشغيلي لا يمرّ صامتًا بل يظهر فيها.
        self._receipt("1000")
        self._payment("300")
        preview = preview_treasury_day(self.company, self.cash, self.today)
        total = (
            Decimal(preview["opening_balance"])
            + Decimal(preview["receipts_total"])
            - Decimal(preview["payments_total"])
            + Decimal(preview["transfers_in_total"])
            - Decimal(preview["transfers_out_total"])
            + Decimal(preview["fx_adjustments_total"])
            + Decimal(preview["other_adjustments"])
        )
        self.assertEqual(total, Decimal(preview["expected_balance"]))
        self.assertEqual(Decimal(preview["other_adjustments"]), Decimal("0.00"))


class ClosingTests(DailyClosingBase):
    def test_closing_without_difference_posts_no_entry(self):
        self._receipt("1000")
        closing = close_treasury_day(
            company=self.company,
            treasury_account=self.cash,
            closing_date=self.today,
            counted_balance=Decimal("11000"),
            created_by=self.user,
        )
        self.assertEqual(closing.status, TreasuryDailyClosing.Status.POSTED)
        self.assertIsNone(closing.journal_entry_id)
        self.assertEqual(closing.difference, Decimal("0.00"))

    def test_shortage_posts_variance_entry_and_lowers_balance(self):
        self._receipt("1000")
        closing = close_treasury_day(
            company=self.company,
            treasury_account=self.cash,
            closing_date=self.today,
            counted_balance=Decimal("10900"),
            difference_reason="نقص ١٠٠ جنيه غير مبرَّر — تحت المراجعة",
            created_by=self.user,
        )
        self.assertEqual(closing.difference, Decimal("-100.00"))
        entry = closing.journal_entry
        self.assertIsNotNone(entry)
        lines = {line.account.code: (line.debit, line.credit) for line in entry.lines.all()}
        self.assertEqual(lines["5790"], (Decimal("100.00"), Decimal("0.00")))
        self.assertEqual(lines["1000"], (Decimal("0.00"), Decimal("100.00")))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10900.00"))

    def test_overage_posts_variance_entry(self):
        closing = close_treasury_day(
            company=self.company,
            treasury_account=self.cash,
            closing_date=self.today,
            counted_balance=Decimal("10050"),
            difference_reason="زيادة ٥٠ — خطأ عدّ في أمس",
            created_by=self.user,
        )
        self.assertEqual(closing.difference, Decimal("50.00"))
        lines = {line.account.code: (line.debit, line.credit) for line in closing.journal_entry.lines.all()}
        self.assertEqual(lines["1000"], (Decimal("50.00"), Decimal("0.00")))
        self.assertEqual(lines["5790"], (Decimal("0.00"), Decimal("50.00")))

    def test_difference_requires_a_written_reason(self):
        with self.assertRaises(ValueError) as ctx:
            close_treasury_day(
                company=self.company,
                treasury_account=self.cash,
                closing_date=self.today,
                counted_balance=Decimal("9900"),
                created_by=self.user,
            )
        self.assertIn("سبب", str(ctx.exception))
        self.assertFalse(TreasuryDailyClosing.objects.exists())

    def test_same_day_cannot_be_closed_twice(self):
        close_treasury_day(
            company=self.company,
            treasury_account=self.cash,
            closing_date=self.today,
            counted_balance=Decimal("10000"),
            created_by=self.user,
        )
        with self.assertRaises(ValueError):
            close_treasury_day(
                company=self.company,
                treasury_account=self.cash,
                closing_date=self.today,
                counted_balance=Decimal("10000"),
                created_by=self.user,
            )

    def test_closing_must_follow_date_order(self):
        close_treasury_day(
            company=self.company,
            treasury_account=self.cash,
            closing_date=self.today,
            counted_balance=Decimal("10000"),
            created_by=self.user,
        )
        with self.assertRaises(ValueError):
            close_treasury_day(
                company=self.company,
                treasury_account=self.cash,
                closing_date=self.yesterday,
                counted_balance=Decimal("10000"),
                created_by=self.user,
            )


class ClosedDayLockTests(DailyClosingBase):
    def _close_today(self):
        return close_treasury_day(
            company=self.company,
            treasury_account=self.cash,
            closing_date=self.today,
            counted_balance=Decimal("10000"),
            created_by=self.user,
        )

    def test_movement_on_closed_day_is_rejected(self):
        self._close_today()
        with self.assertRaises(ValueError) as ctx:
            self._receipt("200")
        self.assertIn("مقفول", str(ctx.exception))

    def test_backdated_movement_into_closed_day_is_rejected(self):
        self._close_today()
        with self.assertRaises(ValueError):
            self._receipt("200", day=self.yesterday)

    def test_reversing_the_closing_reopens_the_day(self):
        closing = close_treasury_day(
            company=self.company,
            treasury_account=self.cash,
            closing_date=self.today,
            counted_balance=Decimal("9950"),
            difference_reason="عجز ٥٠",
            created_by=self.user,
        )
        reverse_treasury_daily_closing(closing, reason="عجز اتصحح", created_by=self.user)
        closing.refresh_from_db()
        self.assertEqual(closing.status, TreasuryDailyClosing.Status.REVERSED)
        self.assertIsNotNone(closing.reversal_entry_id)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10000.00"))
        # اليوم مفتوح من جديد: حركة بتاريخه تمر.
        self._receipt("200")
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10200.00"))


class DailyClosingApiTests(DailyClosingBase):
    def test_preview_and_close_through_the_api(self):
        self._receipt("500")
        resp = self.client.get(
            "/api/treasury/daily-closings/preview/",
            {"treasury_account": self.cash.pk, "date": self.today.isoformat()},
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["expected_balance"]), Decimal("10500.00"))

        resp = self.client.post(
            "/api/treasury/daily-closings/",
            {
                "treasury_account": self.cash.pk,
                "closing_date": self.today.isoformat(),
                "counted_balance": "10480",
                "difference_reason": "عجز ٢٠",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["difference"]), Decimal("-20.00"))
        self.assertEqual(resp.data["status"], "POSTED")

    def test_api_requires_reason_for_a_difference(self):
        resp = self.client.post(
            "/api/treasury/daily-closings/",
            {
                "treasury_account": self.cash.pk,
                "closing_date": self.today.isoformat(),
                "counted_balance": "9000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
