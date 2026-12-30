"""جدول إطفاء إيراد مقدم (بندا ٢٢ و٢٦).

- ٢٢: اعتراف إيراد مقدم لخدمة مستقبلية كان يصفّر 2140 يوم القبض. الآن
  لمقدمة لها مدة خدمة جدول إطفاء شهري، والإيراد يُعترف به سطرًا سطرًا.
- ٢٦: لا جدول إطفاء ولا مانع إقفال → جدول + مانع إقفال لسطر مستحق غير مرحّل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from core.clock import today as clock_today
from accounting.closing import pre_close_check
from accounting.services import effective_journal_lines, get_account, post_journal
from core.models import FiscalYear, Period
from partners.services import create_customer_with_opening
from retail.models import CustomerAdvanceScheduleLine
from retail.services import (
    create_customer_advance,
    due_advance_schedule_lines,
    generate_advance_schedule,
    post_advance_schedule_line,
    recognize_customer_advance,
    reverse_customer_advance_recognition,
)
from retail.tests import make_company
from treasury.models import TreasuryAccount


def _balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return debit - credit


@override_settings(TEST_TODAY=datetime.date(2026, 12, 20))
class AdvanceScheduleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل إطفاء", opening_balance=0)
        cls.today = clock_today()
        cls.treasury = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق إطفاء",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        year = cls.today.year
        fiscal_year = FiscalYear.objects.filter(
            company=cls.company, start_date__lte=cls.today, end_date__gte=cls.today
        ).first()
        if fiscal_year is None:
            fiscal_year = FiscalYear.objects.create(
                company=cls.company,
                name=str(year),
                start_date=datetime.date(year, 1, 1),
                end_date=datetime.date(year, 12, 31),
            )
        for month in range(1, 13):
            start = datetime.date(year, month, 1)
            end = datetime.date(year + (month == 12), month % 12 + 1, 1) - datetime.timedelta(days=1)
            Period.objects.get_or_create(
                fiscal_year=fiscal_year, name=f"{year}-{month:02d}", defaults={"start_date": start, "end_date": end}
            )
        post_journal(
            company=cls.company,
            entry_date=cls.today - datetime.timedelta(days=10),
            description="رصيد نقدي افتتاحي",
            lines=[
                {"account": get_account(cls.company, "1000"), "debit": Decimal("50000"), "credit": Decimal("0")},
                {"account": get_account(cls.company, "3000"), "debit": Decimal("0"), "credit": Decimal("50000")},
            ],
            branch=cls.branch,
        )

    def _advance(self, *, start=datetime.date(2026, 1, 1), months=12, amount=Decimal("1000")):
        advance = create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.treasury,
            amount=amount,
            advance_date=start,
            created_by=self.user,
        )
        advance.service_start_date = start
        advance.service_months = months
        advance.save(update_fields=["service_start_date", "service_months"])
        return advance

    def test_schedule_lines_split_amount_with_rounding(self):
        advance = self._advance()
        lines = generate_advance_schedule(advance, created_by=self.user)
        self.assertEqual(len(lines), 12)
        self.assertEqual(sum(line.amount for line in lines), Decimal("1000"))
        self.assertEqual(lines[0].period_end, datetime.date(2026, 1, 31))
        self.assertEqual(lines[-1].period_end, datetime.date(2026, 12, 31))
        self.assertTrue(all(line.status == CustomerAdvanceScheduleLine.Status.PENDING for line in lines))

    def test_posting_one_line_recognizes_only_that_month(self):
        advance = self._advance()
        lines = generate_advance_schedule(advance, created_by=self.user)
        self.assertEqual(_balance(self.company, "2140"), Decimal("-1000.00"))

        post_advance_schedule_line(lines[0], created_by=self.user)
        advance.refresh_from_db()
        lines[0].refresh_from_db()
        self.assertEqual(lines[0].status, CustomerAdvanceScheduleLine.Status.POSTED)
        self.assertEqual(advance.recognized_amount, Decimal("83.33"), "الإيراد المعترف به شهر واحد فقط")
        self.assertEqual(_balance(self.company, "2140"), Decimal("-916.67"), "2140 لا يُصفَّر يوم القبض")
        self.assertEqual(_balance(self.company, "4000"), Decimal("-83.33"))

    def test_bulk_recognition_refused_when_schedule_exists(self):
        advance = self._advance()
        generate_advance_schedule(advance, created_by=self.user)
        with self.assertRaisesMessage(ValueError, "جدول إطفاء"):
            recognize_customer_advance(
                advance, amount=Decimal("1000"), recognition_date=self.today, created_by=self.user
            )

    def test_future_period_line_refused(self):
        advance = self._advance(start=datetime.date(2026, 12, 1), months=3)
        lines = generate_advance_schedule(advance, created_by=self.user)
        self.assertGreater(lines[0].period_end, self.today)
        with self.assertRaisesMessage(ValueError, "لم ينتهِ بعد"):
            post_advance_schedule_line(lines[0], created_by=self.user)

    def test_due_lines_are_reported_and_block_closing(self):
        advance = self._advance()
        generate_advance_schedule(advance, created_by=self.user)
        fiscal_year = FiscalYear.objects.get(company=self.company, start_date__lte=self.today, end_date__gte=self.today)

        # إقفال السنة يطالب بكل سطر انتهى شهره — ديسمبر ينتهي بنهاية السنة نفسها.
        due = due_advance_schedule_lines(self.company, fiscal_year.end_date)
        self.assertEqual(len(due), 12)

        blockers = pre_close_check(self.company, fiscal_year)
        kinds = {blocker["kind"] for blocker in blockers}
        self.assertIn("advance_schedule_due", kinds, "سطر إطفاء مستحق غير مرحّل يمنع الإقفال")

        # شهر ديسمبر لم ينتهِ بعد (اليوم ٢٠ ديسمبر)، فلا يُرحَّل إيراد لم يُكتسب.
        for line in due:
            if line.period_end <= self.today:
                post_advance_schedule_line(line, created_by=self.user)
        remaining = due_advance_schedule_lines(self.company, fiscal_year.end_date)
        self.assertEqual(len(remaining), 1, "ديسمبر وحده يبقى مستحقًا حتى نهاية شهره")

        blockers = [b for b in pre_close_check(self.company, fiscal_year) if b["kind"] == "advance_schedule_due"]
        self.assertEqual(len(blockers), 1, "المانع يبقى لشهر لم ينتهِ فقط")
        self.assertEqual(blockers[0]["count"], 1, "بعد ترحيل سطور الشهور المنتهية لا يبقى إلا ديسمبر")

    def test_reversing_recognition_returns_line_to_pending(self):
        advance = self._advance()
        lines = generate_advance_schedule(advance, created_by=self.user)
        post_advance_schedule_line(lines[0], created_by=self.user)
        lines[0].refresh_from_db()
        recognition = lines[0].recognition
        self.assertIsNotNone(recognition)

        reverse_customer_advance_recognition(recognition, created_by=self.user)
        lines[0].refresh_from_db()
        self.assertEqual(lines[0].status, CustomerAdvanceScheduleLine.Status.PENDING)
        self.assertIsNone(lines[0].recognition)

        post_advance_schedule_line(lines[0], created_by=self.user)
        lines[0].refresh_from_db()
        self.assertEqual(lines[0].status, CustomerAdvanceScheduleLine.Status.POSTED)
        advance.refresh_from_db()
        self.assertEqual(advance.recognized_amount, Decimal("83.33"), "لا اعتراف مضاعف بعد إعادة الترحيل")
        self.assertEqual(_balance(self.company, "2140"), Decimal("-916.67"))

    def test_schedule_requires_service_period(self):
        advance = create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.treasury,
            amount=Decimal("500"),
            advance_date=self.today,
            created_by=self.user,
        )
        with self.assertRaisesMessage(ValueError, "مدة الخدمة"):
            generate_advance_schedule(advance, created_by=self.user)
