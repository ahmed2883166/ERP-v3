"""إعادة فتح سنة مالية أُقفلت إقفالًا مبكرًا — ٢٢ ديسمبر ٢٠٢٦.

السيناريو (بند مراجعة محاسبية عالي #٢): سنة مالية تُقفل قبل نهايتها
(allow_early_close لنقل نشاط/تصفية). قيد الإقفال يُرحَّل بتاريخ
fiscal_year.end_date — وهو تاريخ مستقبلي في الإقفال المبكر. عند إعادة
الفتح كان `reopen_fiscal_year` يمرّر التاريخ نفسه إلى `reverse_journal`
الذي يرفض أي تاريخ مستقبلي بـ`assert_not_future`، فتصير السنة غير قابلة
للفتح حتى تنتهي سنتها الميلادية.

الإصلاح: معامل داخلي `_allow_future_date` يمرّره مسار إعادة الفتح وحده،
فيقع عكس قيد الإقفال بتاريخه داخل السنة فتعود أرصدة 4xxx/5xxx ظاهرة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from accounting.closing import close_fiscal_year, reopen_fiscal_year
from accounting.models import JournalEntry
from accounting.services import post_journal, trial_balance
from accounting.tests import make_company
from core.clock import today as clock_today
from core.services import create_fiscal_year
from reports.services import income_statement


@override_settings(TEST_TODAY=datetime.date(2026, 6, 30))
class ReopenEarlyClosedYearTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        # الإقفال المبكر مقصور على المشرف العام.
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        # السنة الجارية: نهايتها 31 ديسمبر وما زال اليوم قبلها، وهي الحالة
        # الوحيدة التي يظهر فيها العيب (قيد إقفال بتاريخ مستقبلي).
        self.fy = create_fiscal_year(self.company, 2026)
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 3, 15),
            description="إيراد اختبار",
            lines=[
                {"account": "1000", "debit": Decimal("1000")},
                {"account": "4000", "credit": Decimal("1000")},
            ],
            created_by=self.user,
        )

    def test_reopen_works_while_year_end_is_still_in_the_future(self):
        self.assertGreater(self.fy.end_date, clock_today())  # إقفال مبكر
        # شرط التست: السنة المقفلة هي الأقدم — نزيل السنوات الأقدم التي
        # يفتحها إعداد الشركة الآن (عبور رأس السنة).
        from core.models import FiscalYear

        FiscalYear.objects.filter(company=self.company, start_date__lt=self.fy.start_date).delete()
        fy, entry = close_fiscal_year(self.company, self.fy, user=self.user, allow_early_close=True)
        self.assertTrue(fy.is_closed)
        self.assertIsNotNone(entry)
        self.assertEqual(entry.entry_date, self.fy.end_date)

        # إعادة الفتح: كانت ترفض برسالة «تاريخ العكس في المستقبل».
        reopen_fiscal_year(self.company, fy, user=self.user)

        fy.refresh_from_db()
        self.assertFalse(fy.is_closed)
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.REVERSED)
        # قيد العكس وقع داخل السنة نفسها فعادت الإيرادات ظاهرة فيها.
        tb = {
            r["code"]: Decimal(r["balance"])
            for r in trial_balance(
                self.company,
                date_from=datetime.date(2026, 1, 1),
                date_to=datetime.date(2026, 12, 31),
            )["rows"]
        }
        self.assertEqual(tb.get("4000", Decimal("0")), Decimal("-1000"))
        self.assertEqual(
            Decimal(
                income_statement(self.company, datetime.date(2026, 1, 1), datetime.date(2026, 12, 31))["net_income"]
            ),
            Decimal("1000.00"),
        )
