"""بند ١٤ من تقرير الضرائب: عكس القيد كان يتوقف على إقفال الشهر الجاري.

العيب: `reverse_journal` يؤرّخ العكس بـ«اليوم» وحده؛ لو كان الشهر الجاري
مقفلًا يرفض العكس بـ«الفترة مقفلة» فيستحيل تصحيح المستند حتى لو الشهر
التالي مفتوح. القاعدة: أول يوم مفتوح ≥ (اليوم أو تاريخ الأصل) عبر
first_open_entry_date، فلا يحتاج العكس إعادة فتح شهر.

النقل نفسه صار **طلبًا صريحًا** لا افتراضيًا: العكس بلا طلب يُرفض برسالة
تسمّي تاريخه وتترك للمستخدم اختيار تاريخ مفتوح أو فتح الفترة، لأن النقل
الصامت كان يُخفي عكس المستند في شهر آخر بلا إشارة. الافتراضي والتفاصيل
في tests_dec20_reverse_closed_period_opt_in.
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


class ReverseIntoFirstOpenDayTests(TestCase):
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
            entry_date=datetime.date(2026, 6, 10),
            description="قيد اختبار",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            created_by=self.user,
        )

    # «النهاردة» مثبتة داخل ٢٠٢٦ المقفلة: بلا تثبيت يصبح يوم التشغيل في
    # سنة تالية مفتوحة، فيقع العكس فيها بدل أول يوم مفتوح من ٢٠٢٧.
    @override_settings(TEST_TODAY=datetime.date(2026, 12, 20))
    def test_reversal_moves_to_first_open_day_when_the_caller_asks_explicitly(self):
        # قفل كل فترات ٢٠٢٦ (ومنها «اليوم» في هذا الاختبار) مع ترك ٢٠٢٧ مفتوحة.
        Period.objects.filter(fiscal_year__company=self.company, fiscal_year__start_date__year=2026).update(
            is_closed=True
        )
        reversal = reverse_journal(
            self.entry,
            created_by=self.user,
            on_closed_period=CLOSED_PERIOD_NEXT_OPEN,
            closed_period_shift_reason="عكس مستند سنة مقفولة — يُرحَّل في أول فترة مفتوحة",
        )
        self.assertEqual(reversal.entry_date, datetime.date(2027, 1, 1))
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, "REVERSED")

    # «النهاردة» مثبتة داخل ٢٠٢٦ المقفلة: بلا تثبيت يصبح يوم التشغيل في
    # سنة تالية مفتوحة، فيقع العكس فيها بدل أن يُرفض.
    @override_settings(TEST_TODAY=datetime.date(2026, 12, 20))
    def test_reversal_does_not_move_when_the_caller_does_not_ask(self):
        """بلا طلب صريح: رفض، ومفيش قيد عكس في أي فترة تانية."""
        Period.objects.filter(fiscal_year__company=self.company, fiscal_year__start_date__year=2026).update(
            is_closed=True
        )
        with self.assertRaisesMessage(ValueError, "مقفلة"):
            reverse_journal(self.entry, created_by=self.user)
        self.assertFalse(JournalEntry.objects.filter(reversal_of=self.entry).exists())
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, "POSTED")

    # «النهاردة» مثبتة على 20/12/2026 (فترة ديسمبر المفتوحة وحدها):
    # بلا تثبيت كان التست يفترض أن يوم التشغيل هو 20 ديسمبر نفسه.
    @override_settings(TEST_TODAY=datetime.date(2026, 12, 20))
    def test_reversal_stays_today_when_today_is_open(self):
        Period.objects.filter(fiscal_year__company=self.company, fiscal_year__start_date__year=2026).update(
            is_closed=True
        )
        Period.objects.filter(
            fiscal_year__company=self.company,
            fiscal_year__start_date__year=2026,
            start_date__lte=datetime.date(2026, 12, 31),
            end_date__gte=datetime.date(2026, 12, 1),
        ).update(is_closed=False)
        reversal = reverse_journal(self.entry, created_by=self.user)
        self.assertEqual(reversal.entry_date, datetime.date(2026, 12, 20))
