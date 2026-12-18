"""ACC-02: عكس الاستحقاق/الاستهلاك حين فترة القيد الأصلي مقفلة.

السياسة (بعد تعديل ١٨ ديسمبر): بلا تاريخ صريح يُرحَّل العكس بتاريخ
التنفيذ (اليوم) لا بتاريخ القيد الأصلي، فلا تُعاد كتابة فترة سابقة
أُصدرت تقاريرها؛ وإن كانت فترة اليوم مقفلة فرحّل أول يوم في أول فترة
مفتوحة تبدأ بعده. التاريخ الصريح يجب أن يكون داخل فترة مفتوحة، وبلا
فترة مفتوحة مناسبة يُرفض العكس بوضوح وبلا أي قيد.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import effective_journal_lines, get_account, seed_default_chart
from core.models import Period
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from .models import Accrual, Amortization
from .services import (
    amortize_prepayment,
    pay_accrual,
    record_accrual,
    record_prepayment,
    reverse_accrual,
    reverse_accrual_payment,
    reverse_amortization,
    reverse_prepayment,
)


def gl_balance(company, code, *, through=None):
    lines = effective_journal_lines(company).filter(account__code=code)
    if through is not None:
        lines = lines.filter(entry__entry_date__lte=through)
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return debit - credit


class ClosedPeriodReversalTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        create_fiscal_year(self.company, 2026)
        create_fiscal_year(self.company, 2027)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل الصندوق",
        )
        self.expense = get_account(self.company, "6000")

    def _close_month(self, year, month):
        updated = Period.objects.filter(
            fiscal_year__company=self.company,
            start_date=datetime.date(year, month, 1),
        ).update(is_closed=True)
        self.assertEqual(updated, 1)

    def _record_accrual(self, record_date=datetime.date(2027, 1, 10), amount=Decimal("12000")):
        return record_accrual(
            company=self.company,
            expense_account=self.expense,
            amount=amount,
            description="إيجار",
            due_date=record_date + datetime.timedelta(days=20),
            record_date=record_date,
        )

    def _record_amortization(self):
        # الشهر غير مستقبلي: ترحيل قسط شهر لم يأتِ بعد مرفوض بالسياسة
        # الجديدة (بند ٦/١٣)، وموضوع هذا الملف عكس القسط في فترة مقفلة.
        prep = record_prepayment(
            company=self.company,
            expense_account=self.expense,
            total_amount=Decimal("12000"),
            months=12,
            start_month=datetime.date(2026, 11, 1),
            description="إيجار سنة",
            treasury_account=self.cash,
            record_date=datetime.date(2026, 11, 1),
        )
        return amortize_prepayment(prep, 2026, 11)

    def test_reverse_accrual_in_closed_period_posts_in_first_open_period(self):
        accrual = self._record_accrual()
        self._close_month(2027, 1)

        reversed_accrual = reverse_accrual(accrual.pk)

        reversal = JournalEntry.objects.get(reversal_of=accrual.record_journal)
        self.assertEqual(reversed_accrual.status, Accrual.Status.REVERSED)
        self.assertEqual(reversal.entry_date, datetime.date(2027, 2, 1))
        # أثر يناير المقفل باقٍ كما هو حتى نهاية يناير، والعكس في فبراير.
        self.assertEqual(gl_balance(self.company, "6000", through=datetime.date(2027, 1, 31)), Decimal("12000"))
        self.assertEqual(gl_balance(self.company, "2120", through=datetime.date(2027, 1, 31)), Decimal("-12000"))
        self.assertEqual(gl_balance(self.company, "6000"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2120"), Decimal("0"))

    def test_reversal_dated_today_keeps_earlier_ledger_intact(self):
        """L-003: العكس لا يعيد كتابة فترة سابقة — الميزان حتى تاريخ القيد
        الأصلي لا يتغير، وأثر العكس يظهر في تاريخ التنفيذ وحده."""
        accrual = self._record_accrual(record_date=datetime.date(2026, 12, 5))
        before = gl_balance(self.company, "6000", through=datetime.date(2026, 12, 5))

        reverse_accrual(accrual.pk)

        self.assertEqual(gl_balance(self.company, "6000", through=datetime.date(2026, 12, 5)), before)
        self.assertEqual(gl_balance(self.company, "6000", through=datetime.date.today()), Decimal("0"))

    def test_reverse_amortization_in_closed_period_posts_on_execution_date(self):
        row = self._record_amortization()
        self.assertEqual(row.journal_entry.entry_date, datetime.date(2026, 11, 30))
        self._close_month(2026, 11)

        reversed_row = reverse_amortization(row.pk)

        reversal = JournalEntry.objects.get(reversal_of=row.journal_entry)
        self.assertEqual(reversed_row.status, Amortization.Status.REVERSED)
        # شهر القسط (نوفمبر) مقفل، والعكس بتاريخ التنفيذ في فترة مفتوحة.
        self.assertEqual(reversal.entry_date, datetime.date.today())
        self.assertEqual(gl_balance(self.company, "6000", through=datetime.date(2026, 11, 30)), Decimal("1000"))
        self.assertEqual(gl_balance(self.company, "1300", through=datetime.date(2026, 11, 30)), Decimal("11000"))
        self.assertEqual(gl_balance(self.company, "6000"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1300"), Decimal("12000"))

    def test_explicit_reversal_date_in_open_period_is_used(self):
        accrual = self._record_accrual(record_date=datetime.date(2027, 2, 10))
        self._close_month(2027, 2)

        reverse_accrual(accrual.pk, reversal_date="2027-03-15")

        reversal = JournalEntry.objects.get(reversal_of=accrual.record_journal)
        self.assertEqual(reversal.entry_date, datetime.date(2027, 3, 15))

    def test_explicit_reversal_date_in_closed_period_is_refused(self):
        row = self._record_amortization()
        self._close_month(2026, 11)
        self._close_month(2026, 12)

        with self.assertRaisesMessage(ValidationError, "داخل فترة مقفلة"):
            reverse_amortization(row.pk, reversal_date=datetime.date(2026, 12, 15))

        row.refresh_from_db()
        self.assertEqual(row.status, Amortization.Status.POSTED)
        self.assertFalse(JournalEntry.objects.filter(reversal_of=row.journal_entry).exists())

    def test_no_later_open_period_refuses_clearly_without_posting(self):
        accrual = self._record_accrual(record_date=datetime.date(2027, 12, 10))
        self._close_month(2027, 12)

        with self.assertRaisesMessage(ValidationError, "لا توجد فترة مفتوحة لاحقة"):
            reverse_accrual(accrual.pk)

        accrual.refresh_from_db()
        self.assertEqual(accrual.status, Accrual.Status.OPEN)
        self.assertFalse(JournalEntry.objects.filter(reversal_of=accrual.record_journal).exists())
        self.assertEqual(gl_balance(self.company, "2120"), Decimal("-12000"))


class AccrualRecordPeriodCoverageTests(TestCase):
    """AC-01: قاعدة الفترة المفتوحة تحكم تسجيل الاستحقاق وعكسه معًا.

    شركة فتراتها لسنة 2026 فقط: تسجيل استحقاق بتاريخ 2027 مرفوض
    بوضوح بدل أن يُنشأ استحقاق يتعذّر عكسه، والتسجيل داخل فترة
    مفتوحة يُعكس عادةً بتاريخ قيده.
    """

    def setUp(self):
        self.company = create_company_with_setup(name="شركة 2026", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        create_fiscal_year(self.company, 2026)
        self.expense = get_account(self.company, "6000")

    def _record(self, record_date):
        return record_accrual(
            company=self.company,
            expense_account=self.expense,
            amount=Decimal("12000"),
            description="إيجار",
            due_date=datetime.date(2027, 1, 31),
            record_date=record_date,
        )

    def test_record_outside_any_open_period_is_refused(self):
        with self.assertRaisesMessage(ValidationError, "خارج فترة محاسبية مفتوحة"):
            self._record(datetime.date(2027, 1, 1))

        self.assertFalse(Accrual.objects.filter(company=self.company).exists())
        self.assertFalse(JournalEntry.objects.filter(company=self.company, source_type="accrual").exists())

    def test_record_inside_open_period_reverses_normally(self):
        accrual = self._record(datetime.date(2026, 12, 5))

        reversed_accrual = reverse_accrual(accrual.pk)

        reversal = JournalEntry.objects.get(reversal_of=accrual.record_journal)
        self.assertEqual(reversed_accrual.status, Accrual.Status.REVERSED)
        # العكس بتاريخ التنفيذ لا بتاريخ القيد الأصلي (فلا تُعاد كتابة فترة
        # سابقة أُصدرت تقاريرها)، ولا يسبق تاريخ القيد الأصلي.
        self.assertEqual(reversal.entry_date, datetime.date.today())
        self.assertEqual(gl_balance(self.company, "6000"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2120"), Decimal("0"))


class TreasuryReversalDateTests(TestCase):
    """AC-02: عكس الدفعة وعكس المقدم بتاريخ مطابق لسياسة عكس الاستحقاق.

    حركة الخزينة العكسية تُؤرَّخ بتاريخ التنفيذ (اليوم) كما في العهد
    والشيكات، وأول يوم في أول فترة مفتوحة لو كان اليوم داخل فترة مقفلة.
    """

    def setUp(self):
        self.company = create_company_with_setup(name="شركة الخزينة", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        create_fiscal_year(self.company, 2026)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.funding = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل الصندوق",
        )
        self.expense = get_account(self.company, "6000")

    def _close_month(self, year, month):
        updated = Period.objects.filter(
            fiscal_year__company=self.company,
            start_date=datetime.date(year, month, 1),
        ).update(is_closed=True)
        self.assertEqual(updated, 1)

    def _paid_accrual(self):
        accrual = record_accrual(
            company=self.company,
            expense_account=self.expense,
            amount=Decimal("1000"),
            description="إيجار",
            due_date=datetime.date(2026, 3, 31),
            record_date=datetime.date(2026, 3, 1),
        )
        return pay_accrual(
            accrual,
            treasury_account=self.cash,
            amount=Decimal("400"),
            payment_date=datetime.date(2026, 3, 5),
        )

    def _prepayment(self):
        return record_prepayment(
            company=self.company,
            expense_account=self.expense,
            total_amount=Decimal("1200"),
            months=12,
            start_month=datetime.date(2026, 3, 1),
            description="إيجار سنة",
            treasury_account=self.cash,
            record_date=datetime.date(2026, 3, 1),
        )

    def test_payment_reversal_uses_execution_date_in_open_period(self):
        payment = self._paid_accrual()

        reverse_accrual_payment(payment.pk)

        payment.refresh_from_db()
        counter = payment.reversal_transaction
        self.assertEqual(counter.transaction_date, datetime.date.today())
        self.assertEqual(counter.journal_entry.entry_date, datetime.date.today())

    def test_payment_reversal_in_closed_period_posts_in_first_open_period(self):
        payment = self._paid_accrual()
        self._close_month(2026, 3)

        reverse_accrual_payment(payment.pk)

        payment.refresh_from_db()
        counter = payment.reversal_transaction
        self.assertEqual(counter.transaction_date, datetime.date.today())
        self.assertEqual(counter.journal_entry.entry_date, datetime.date.today())

    def test_prepayment_reversal_uses_execution_date_in_open_period(self):
        prep = self._prepayment()

        reverse_prepayment(prep.pk)

        counter = TreasuryTransaction.objects.filter(
            company=self.company, kind=TreasuryTransaction.Kind.RECEIPT
        ).exclude(pk=self.funding.pk)
        self.assertEqual(counter.count(), 1)
        self.assertEqual(counter.get().transaction_date, datetime.date.today())

    def test_prepayment_reversal_in_closed_period_posts_in_first_open_period(self):
        prep = self._prepayment()
        self._close_month(2026, 3)

        reverse_prepayment(prep.pk)

        counter = TreasuryTransaction.objects.filter(
            company=self.company, kind=TreasuryTransaction.Kind.RECEIPT
        ).exclude(pk=self.funding.pk)
        self.assertEqual(counter.count(), 1)
        self.assertEqual(counter.get().transaction_date, datetime.date.today())
