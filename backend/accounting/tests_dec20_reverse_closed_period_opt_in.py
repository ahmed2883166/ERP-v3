"""عكس في فترة مقفلة: رفض افتراضي، ونقل صريح بسبب مكتوب.

كان `reverse_journal` ينقل تاريخ العكس بصمت إلى أول يوم مفتوح حين لا
يمرّر المستدعي تاريخًا (علاج بند ١٤)، فيُرحَّل عكس فاتورة أو دفعة أو شيك
في شهر مقفول داخل الشهر التالي بلا إشارة: تقرير الشهر المقفول لا يتغيّر
وتقرير الشهر التالي يتلوّث. القاعدة الآن: الافتراضي رفض برسالة تسمّي
تاريخ العكس وتترك للمستخدم القرار، والنقل لا يقع إلا بطلب صريح
(`on_closed_period=CLOSED_PERIOD_NEXT_OPEN`) مع سبب مكتوب
(`closed_period_shift_reason`).
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from accounting.models import JournalEntry
from accounting.services import (
    CLOSED_PERIOD_NEXT_OPEN,
    get_account,
    post_journal,
    reverse_journal,
    seed_default_chart,
)
from core.models import Period, User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name

TODAY = datetime.date(2026, 6, 20)


@override_settings(TEST_TODAY=TODAY)
class ClosedPeriodReversalOptInTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        create_fiscal_year(self.company, 2026)
        create_fiscal_year(self.company, 2027)
        self.entry = post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 5, 10),
            description="قيد اختبار",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            created_by=self.user,
        )

    # أدوات -----------------------------------------------------------------

    def _close_months(self, *months, year=2026):
        for month in months:
            Period.objects.filter(
                fiscal_year__company=self.company,
                start_date__year=year,
                start_date__month=month,
            ).update(is_closed=True)

    def _entry_count(self):
        return JournalEntry.objects.filter(company=self.company).count()

    def _assert_nothing_reversed(self):
        """الرفض لا يترك أي أثر: لا قيد عكس في أي فترة، والأصل كما هو."""
        self.assertEqual(self._entry_count(), 1)
        self.assertFalse(JournalEntry.objects.filter(reversal_of=self.entry).exists())
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, JournalEntry.Status.POSTED)

    # الافتراضي: رفض --------------------------------------------------------

    def test_reversal_into_a_closed_period_is_refused_by_default(self):
        self._close_months(6)  # شهر «اليوم» مقفول، ويوليو مفتوح
        with self.assertRaisesMessage(ValueError, "مقفلة"):
            reverse_journal(self.entry, created_by=self.user)
        self._assert_nothing_reversed()

    def test_refusal_message_names_the_date_and_the_two_ways_out(self):
        self._close_months(6)
        with self.assertRaises(ValueError) as ctx:
            reverse_journal(self.entry, created_by=self.user)
        message = str(ctx.exception)
        self.assertIn("20/06/2026", message)
        self.assertIn("فترة مفتوحة", message)
        self.assertIn("افتح الفترة", message)

    def test_refusal_message_names_the_nearest_open_period(self):
        self._close_months(6)
        with self.assertRaises(ValueError) as ctx:
            reverse_journal(self.entry, created_by=self.user)
        self.assertIn("01/07/2026", str(ctx.exception))

    def test_unknown_on_closed_period_value_is_refused(self):
        with self.assertRaisesMessage(ValueError, "غير معروفة"):
            reverse_journal(self.entry, created_by=self.user, on_closed_period="shift")
        self._assert_nothing_reversed()

    def test_explicit_date_inside_a_closed_period_is_still_refused(self):
        self._close_months(6)
        with self.assertRaisesMessage(ValueError, "مقفلة"):
            reverse_journal(self.entry, created_by=self.user, entry_date=datetime.date(2026, 6, 5))
        self._assert_nothing_reversed()

    # تاريخ صريح في فترة مفتوحة: يترحّل عادي -------------------------------

    def test_explicit_date_in_an_open_period_posts_normally(self):
        # مايو مفتوح وتاريخه بعد تاريخ القيد وغير مستقبلي؛ يونيو (شهر
        # «اليوم») مقفول فيُرفض المسار الافتراضي.
        self._close_months(6)
        reversal = reverse_journal(self.entry, created_by=self.user, entry_date=datetime.date(2026, 5, 15))
        self.assertEqual(reversal.entry_date, datetime.date(2026, 5, 15))
        self.assertEqual(reversal.reversal_of_id, self.entry.pk)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, JournalEntry.Status.REVERSED)

    def test_old_entry_reversal_with_open_periods_is_unchanged(self):
        """بند ١٤ محفوظ: بلا إقفال، عكس قيد قديم يقع اليوم ويُرحَّل عادي."""
        reversal = reverse_journal(self.entry, created_by=self.user)
        self.assertEqual(reversal.entry_date, TODAY)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, JournalEntry.Status.REVERSED)

    # النقل الصريح ----------------------------------------------------------

    def test_explicit_shift_moves_to_the_first_open_day(self):
        self._close_months(6, 7, 8, 9, 10, 11, 12)
        reversal = reverse_journal(
            self.entry,
            created_by=self.user,
            on_closed_period=CLOSED_PERIOD_NEXT_OPEN,
            closed_period_shift_reason="عكس مستند ديسمبر بعد إقفاله — يُرحَّل في أول فترة مفتوحة",
        )
        self.assertEqual(reversal.entry_date, datetime.date(2027, 1, 1))
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, JournalEntry.Status.REVERSED)

    def test_shift_is_recorded_in_the_reversal_description(self):
        self._close_months(6, 7, 8, 9, 10, 11, 12)
        reason = "عكس مستند ديسمبر بعد إقفاله"
        reversal = reverse_journal(
            self.entry,
            created_by=self.user,
            on_closed_period=CLOSED_PERIOD_NEXT_OPEN,
            closed_period_shift_reason=reason,
        )
        self.assertIn(reason, reversal.description)
        self.assertIn("20/06/2026", reversal.description)
        self.assertIn("01/01/2027", reversal.description)

    def test_shift_note_survives_a_long_original_description(self):
        """post_journal يقصّ البيان عند ٥٠٠ حرف — سطر النقل يُكتب أولًا فلا يُقصّ."""
        self._close_months(6, 7, 8, 9, 10, 11, 12)
        self.entry.description = "ب" * 450
        self.entry.save(update_fields=["description"])
        reversal = reverse_journal(
            self.entry,
            created_by=self.user,
            on_closed_period=CLOSED_PERIOD_NEXT_OPEN,
            closed_period_shift_reason="عكس مستند ديسمبر بعد إقفاله",
        )
        self.assertIn("نُقل تاريخ العكس", reversal.description)
        self.assertIn("01/01/2027", reversal.description)
        self.assertLessEqual(len(reversal.description), 500)

    def test_shift_is_written_to_the_audit_details(self):
        from audit.models import AuditLog

        self._close_months(6, 7, 8, 9, 10, 11, 12)
        reason = "عكس مستند ديسمبر بعد إقفاله"
        reverse_journal(
            self.entry,
            created_by=self.user,
            on_closed_period=CLOSED_PERIOD_NEXT_OPEN,
            closed_period_shift_reason=reason,
        )
        audit = (
            AuditLog.objects.filter(company=self.company, action="reverse", object_id=self.entry.pk)
            .order_by("-id")
            .first()
        )
        shift = audit.details.get("closed_period_shift")
        self.assertIsNotNone(shift)
        self.assertEqual(shift["from"], "2026-06-20")
        self.assertEqual(shift["to"], "2027-01-01")
        self.assertEqual(shift["reason"], reason)

    def test_shift_without_a_written_reason_is_refused(self):
        self._close_months(6, 7, 8, 9, 10, 11, 12)
        with self.assertRaisesMessage(ValueError, "سببًا مكتوبًا"):
            reverse_journal(self.entry, created_by=self.user, on_closed_period=CLOSED_PERIOD_NEXT_OPEN)
        self._assert_nothing_reversed()

    def test_shift_with_a_blank_reason_is_refused(self):
        self._close_months(6, 7, 8, 9, 10, 11, 12)
        with self.assertRaisesMessage(ValueError, "سببًا مكتوبًا"):
            reverse_journal(
                self.entry,
                created_by=self.user,
                on_closed_period=CLOSED_PERIOD_NEXT_OPEN,
                closed_period_shift_reason="   ",
            )
        self._assert_nothing_reversed()

    def test_shift_is_refused_when_no_open_period_exists(self):
        self._close_months(*range(1, 13))
        self._close_months(*range(1, 13), year=2027)
        with self.assertRaisesMessage(ValueError, "لا توجد فترة محاسبية مفتوحة"):
            reverse_journal(
                self.entry,
                created_by=self.user,
                on_closed_period=CLOSED_PERIOD_NEXT_OPEN,
                closed_period_shift_reason="عكس مستند قديم",
            )
        self._assert_nothing_reversed()
