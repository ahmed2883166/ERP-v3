"""الأرصدة الشهرية المخزّنة — توزيع فرق القيد الرجعي على الشهور التالية.

قيد بتاريخ قديم كان يُعيد حساب كل شهر من شهره حتى آخر شهر فيه بيانات
(قيد يونيو = سبعة شهور من إعادة الحساب من سطور القيود). الآن يُعاد حساب
شهر القيد فقط، ويُضاف فرقه على الشهور التالية في خطوة واحدة.

هذه الاختبارات تثبت أن النتيجة مطابقة بالحرف لإعادة حساب كل شهر من
سطور القيود (الطريقة القديمة)، وأن تكلفة الترحيل لا تزيد مع بُعد تاريخ
القيد عن آخر شهر فيه بيانات.
"""

import calendar
import datetime
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from accounting.models import AccountPeriodBalance
from accounting.services import (
    _stored_trial_balance,
    get_account,
    post_journal,
    recompute_period_balances,
    reverse_journal,
    trial_balance,
)
from accounting.tests import make_company


def _legacy_recompute_every_month(company, first, last):
    """الطريقة القديمة: إعادة حساب كل شهر بالترتيب من سطور القيود.

    نفس ما كان يفعله الترحيل الرجعي (حلقة على الشهور من شهر القيد حتى
    آخر شهر فيه بيانات)، مأخوذة من الصفر لتكون مرجعًا للمقارنة.
    """
    year, month = first
    while (year, month) <= last:
        recompute_period_balances(company, year, month, use_stored_opening=True)
        month += 1
        if month == 13:
            year, month = year + 1, 1


class BackdatedBalancePropagationTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.cash = get_account(self.company, "1000")
        self.bank = get_account(self.company, "1010")
        self.revenue = get_account(self.company, "4000")
        self.expense = get_account(self.company, "6000")

    # ---- أدوات -----------------------------------------------------------

    def _post(self, entry_date, lines):
        return post_journal(
            company=self.company,
            entry_date=entry_date,
            description="قيد اختبار",
            lines=lines,
            confirm_negative_treasury=True,
        )

    def _post_simple(self, entry_date, debit, credit, amount):
        return self._post(
            entry_date,
            [
                {"account": debit, "debit": Decimal(str(amount)), "credit": Decimal("0")},
                {"account": credit, "debit": Decimal("0"), "credit": Decimal(str(amount))},
            ],
        )

    def _snapshot(self):
        return {
            (row.year, row.month, row.account_id): (row.opening, row.debit, row.credit, row.closing)
            for row in AccountPeriodBalance.objects.filter(company=self.company)
        }

    def _seed_year(self):
        """حركة في كل شهور 2026 (نقدية/إيراد) + مصروف في مارس فقط."""
        for month in range(1, 13):
            self._post_simple(datetime.date(2026, month, 10), self.cash, self.revenue, 100 * month)
        self._post_simple(datetime.date(2026, 3, 5), self.expense, self.cash, 400)

    def _post_backdated(self):
        """قيد بتاريخ يونيو يُرحَّل بعد شهور السنة كلها:

        - يخصم المصروف 6000 بالكامل فيصفّر رصيده في الشهور التالية (صفوف تُحذف).
        - يستخدم البنك 1010 لأول مرة (صفوف جديدة تُنشأ في كل شهر بعده).
        - يزيد النقدية (فرق موجب) ولا يمسّ الإيراد (فرق صفر).
        """
        return self._post(
            datetime.date(2026, 6, 15),
            [
                {"account": self.bank, "debit": Decimal("150"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("250"), "credit": Decimal("0")},
                {"account": self.expense, "debit": Decimal("0"), "credit": Decimal("400")},
            ],
        )

    def _row(self, account, year, month):
        return AccountPeriodBalance.objects.filter(
            company=self.company, account=account, year=year, month=month
        ).first()

    # ---- التكافؤ مع الطريقة القديمة --------------------------------------

    def test_backdated_post_matches_legacy_recompute(self):
        """نفس الأرصدة بالحرف: تحديث الشهور التالية مرة واحدة == إعادة حساب كل شهر."""
        self._seed_year()
        self._post_backdated()
        propagated = self._snapshot()

        AccountPeriodBalance.objects.filter(company=self.company).delete()
        _legacy_recompute_every_month(self.company, (2026, 1), (2026, 12))

        self.assertEqual(propagated, self._snapshot())

    def test_backdated_entry_values_are_right(self):
        """قيم محددة قبل المقارنة حتى لا يمر الاختبار لو أخطأ المساران معًا."""
        self._seed_year()
        self._post_backdated()

        # النقدية: 100+200−100+400+500+(600+250) = 1,950 آخر يونيو.
        july_cash = self._row(self.cash, 2026, 7)
        self.assertEqual(july_cash.opening, Decimal("1950"))
        self.assertEqual(july_cash.debit, Decimal("700"))
        self.assertEqual(july_cash.closing, Decimal("2650"))

        # البنك: أول ظهور له في القيد الرجعي — صف في كل شهر بعده.
        july_bank = self._row(self.bank, 2026, 7)
        self.assertEqual(july_bank.opening, Decimal("150"))
        self.assertEqual(july_bank.closing, Decimal("150"))
        self.assertEqual(july_bank.debit, Decimal("0"))
        self.assertEqual(self._row(self.bank, 2026, 12).closing, Decimal("150"))

        # المصروف صار صفرًا: صفوف الشهور التالية تُحذف كما في إعادة الحساب.
        self.assertEqual(self._row(self.expense, 2026, 6).closing, Decimal("0"))
        self.assertIsNone(self._row(self.expense, 2026, 7))
        self.assertIsNone(self._row(self.expense, 2026, 12))

        # الإيراد فرقه صفر: صفوفه كما هي (لم تُمسّ).
        self.assertEqual(self._row(self.revenue, 2026, 7).opening, Decimal("-2100"))
        self.assertEqual(self._row(self.revenue, 2026, 7).closing, Decimal("-2800"))

    def test_stored_trial_balance_after_backdated_post_equals_live(self):
        """ميزان المراجعة المخزّن بعد القيد الرجعي == الحساب الحي."""
        self._seed_year()
        self._post_backdated()
        date_from, date_to = datetime.date(2026, 1, 1), datetime.date(2026, 12, 31)

        stored = _stored_trial_balance(self.company, date_from, date_to)
        self.assertIsNotNone(stored, "الأرصدة المخزّنة غير مكتملة بعد قيد رجعي")

        AccountPeriodBalance.objects.filter(company=self.company).delete()
        live = trial_balance(self.company, date_from, date_to)
        self.assertEqual(stored, live)

    def test_every_month_after_backdated_entry_matches_live(self):
        """كل شهر بعد القيد الرجعي: ميزانه المخزّن == الحي (لا افتتاح قديم عالق)."""
        self._seed_year()
        self._post_backdated()
        for month in range(1, 13):
            date_from = datetime.date(2026, month, 1)
            date_to = datetime.date(2026, month, calendar.monthrange(2026, month)[1])
            with self.subTest(month=month):
                stored = _stored_trial_balance(self.company, date_from, date_to)
                self.assertIsNotNone(stored)
                live = trial_balance(self.company, date_from, date_to)
                self.assertEqual(stored, live)

    def test_reversal_of_backdated_entry_nets_out(self):
        """عكس القيد الرجعي يرجّع أرصدة الشهور التالية لأصلها (count both)."""
        self._seed_year()
        entry = self._post_backdated()
        reverse_journal(entry, entry_date=datetime.date(2026, 8, 1))
        reversed_state = self._snapshot()

        AccountPeriodBalance.objects.filter(company=self.company).delete()
        _legacy_recompute_every_month(self.company, (2026, 1), (2026, 12))
        self.assertEqual(reversed_state, self._snapshot())

        # بعد العكس: البنك صفر في أغسطس (قيد يونيو + عكسه)، وصفوف الشهور
        # التالية تُحذف لأنها صارت بلا رصيد ولا حركة — كما في إعادة الحساب.
        self.assertEqual(self._row(self.bank, 2026, 8).opening, Decimal("150"))
        self.assertEqual(self._row(self.bank, 2026, 8).closing, Decimal("0"))
        self.assertIsNone(self._row(self.bank, 2026, 9))

    def test_gap_month_without_rows_inherits_carried_balance(self):
        """شهر فارغ بين شهرين محسوبين يرث رصيد ما قبله بعد القيد الرجعي.

        (هذه هي الحالة التي كشفت الثغرة: يناير ثم مارس بلا صفوف لفبراير.)
        """
        self._post_simple(datetime.date(2026, 1, 10), self.cash, self.revenue, 1000)
        self._post_simple(datetime.date(2026, 3, 5), self.cash, self.revenue, 500)
        self.assertIsNone(self._row(self.cash, 2026, 2), "فبراير بدأ بلا صفوف")

        self._post_simple(datetime.date(2026, 1, 20), self.cash, self.revenue, 200)
        propagated = self._snapshot()

        AccountPeriodBalance.objects.filter(company=self.company).delete()
        _legacy_recompute_every_month(self.company, (2026, 1), (2026, 3))
        self.assertEqual(propagated, self._snapshot())

        feb = self._row(self.cash, 2026, 2)
        self.assertEqual(feb.opening, Decimal("1200"))
        self.assertEqual(feb.closing, Decimal("1200"))
        feb_balance = trial_balance(
            self.company, date_from=datetime.date(2026, 2, 1), date_to=datetime.date(2026, 2, 28)
        )
        self.assertEqual(Decimal(feb_balance["rows"][0]["balance"]), Decimal("1200.00"))

    # ---- التكلفة ---------------------------------------------------------

    def test_cost_does_not_grow_with_entry_date_distance(self):
        """قيد رجعي بعيد (فبراير) لا يكلّف استعلامات أكثر من قيد قريب (نوفمبر).

        إعادة الحساب القديمة كانت تنفّذ استعلامات تجميع لكل شهر بين تاريخ
        القيد وآخر شهر؛ الآن الشهور التالية تُحدَّث في خطوة واحدة.
        """
        self._seed_year()
        with CaptureQueriesContext(connection) as near:
            self._post_simple(datetime.date(2026, 11, 20), self.bank, self.revenue, 10)
        with CaptureQueriesContext(connection) as far:
            self._post_simple(datetime.date(2026, 2, 20), self.bank, self.revenue, 10)

        self.assertEqual(
            len(far.captured_queries),
            len(near.captured_queries),
            "تكلفة القيد الرجعي ما زالت تزيد مع بُعد تاريخه",
        )

    def test_backdated_post_into_month_without_rows(self):
        """شهر بلا صفوف سابقة (يناير) يُرحَّل فيه قيد رجعي بعد السنة كلها."""
        self._seed_year()
        self._post(
            datetime.date(2026, 1, 20),
            [
                {"account": self.bank, "debit": Decimal("90"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("90")},
            ],
        )
        propagated = self._snapshot()

        AccountPeriodBalance.objects.filter(company=self.company).delete()
        _legacy_recompute_every_month(self.company, (2026, 1), (2026, 12))
        self.assertEqual(propagated, self._snapshot())

        # البنك: صف من يناير (حركة الشهر) وصفوف افتتاح/ختام 90 في فبراير onward.
        self.assertEqual(self._row(self.bank, 2026, 1).closing, Decimal("90"))
        self.assertEqual(self._row(self.bank, 2026, 2).opening, Decimal("90"))
