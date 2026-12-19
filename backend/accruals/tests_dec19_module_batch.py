"""بنود موديول المستحقات والمقدمات — دفعة ١٩ ديسمبر.

- M-004: استهلاك مقدم داخل فترة مقفلة يُرفض، ويُتخطّى في التشغيل الجماعي.
- M-005: إنهاء مبكر للمقدم برد جزئي/كلي + شطب المتبقي.
- M-010: الأقساط الصفرية بعد التقريب لا تُرحَّل ولا تمنع إقفال السنة.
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
from cost_centers.models import CostCenter
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from .models import Amortization, Prepayment
from .services import (
    amortize_prepayment,
    due_prepayment_amortization,
    record_prepayment,
    run_amortization,
    terminate_prepayment,
)


def gl_balance(company, code, *, through=None):
    lines = effective_journal_lines(company).filter(account__code=code)
    if through is not None:
        lines = lines.filter(entry__entry_date__lte=through)
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return debit - credit


class _Base(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        create_fiscal_year(self.company, 2025)
        create_fiscal_year(self.company, 2026)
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
            amount=Decimal("500000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل الصندوق",
        )
        self.expense = get_account(self.company, "6000")

    def _prep(self, total="12000", months=12, start=(2026, 1), record=datetime.date(2026, 1, 1)):
        return record_prepayment(
            company=self.company,
            expense_account=self.expense,
            total_amount=Decimal(total),
            months=months,
            start_month=datetime.date(start[0], start[1], 1),
            description="إيجار سنة",
            treasury_account=self.cash,
            record_date=record,
        )

    def _close_month(self, year, month):
        Period.objects.filter(
            fiscal_year__company=self.company,
            start_date=datetime.date(year, month, 1),
        ).update(is_closed=True)


class AmortizationClosedPeriodTests(_Base):
    """M-004: لا استهلاك داخل فترة مقفلة."""

    def test_amortize_into_closed_period_is_refused_without_posting(self):
        prep = self._prep(start=(2026, 2), record=datetime.date(2026, 2, 1))
        self._close_month(2026, 2)
        with self.assertRaisesMessage(ValidationError, "فترة محاسبية مقفلة"):
            amortize_prepayment(prep, 2026, 2)
        self.assertFalse(Amortization.objects.filter(prepayment=prep).exists())
        # لا قيد استهلاك على المصروف ولا نقص في الأصل.
        self.assertEqual(gl_balance(self.company, "6000"), Decimal("0"))

    def test_bulk_run_skips_closed_period_instead_of_failing(self):
        prep = self._prep(start=(2026, 2), record=datetime.date(2026, 2, 1))
        self._close_month(2026, 2)
        result = run_amortization(self.company, 2026, 2)
        self.assertEqual(result["prepayments_posted"], 0)
        self.assertEqual(result["errors"], [])
        self.assertTrue(any(row["prepayment"] == prep.pk and "مقفلة" in row["reason"] for row in result["skipped"]))


class ZeroInstallmentTests(_Base):
    """M-010: قسط صفري بعد التقريب لا يُرحَّل ولا يحبس إقفال السنة."""

    def test_tiny_prepayment_zero_months_do_not_crash_bulk_run(self):
        # 0.05 على ١٢ شهرًا: القسط المستوي 0.004 يقرّب لصفر، فالشهور الأولى صفرية.
        prep = self._prep(total="0.05", months=12, start=(2026, 1), record=datetime.date(2026, 1, 1))
        result = run_amortization(self.company, 2026, 1)
        self.assertEqual(result["errors"], [])
        self.assertTrue(
            any(row["prepayment"] == prep.pk and "صفر" in row["reason"] for row in result["skipped"]),
        )
        self.assertFalse(Amortization.objects.filter(prepayment=prep).exists())

    def test_zero_installment_is_not_reported_as_due(self):
        prep = self._prep(total="0.05", months=12, start=(2026, 1), record=datetime.date(2026, 1, 1))
        due = due_prepayment_amortization(self.company, datetime.date(2026, 6, 30))
        rows = [row for row in due if row["prepayment_id"] == prep.pk]
        # الشهور الصفرية غير مستحقة؛ المستحق الوحيد هو شهر الإجمالي (الشهر ١٢).
        for row in rows:
            self.assertGreater(Decimal(row["amount"]), Decimal("0"))


class EarlyTerminationTests(_Base):
    """M-005: إنهاء مبكر برد جزئي وشطب المتبقي."""

    def test_partial_refund_and_write_off_close_the_prepayment(self):
        prep = self._prep()
        amortize_prepayment(prep, 2026, 1)
        amortize_prepayment(prep, 2026, 2)
        prep.refresh_from_db()
        remaining = prep.remaining_balance
        self.assertEqual(remaining, Decimal("10000.00"))
        cash_before = gl_balance(self.company, "1000")
        expense_before = gl_balance(self.company, "6000")

        terminate_prepayment(
            prep.pk,
            termination_date=datetime.date(2026, 3, 15),
            refund_amount=Decimal("4000"),
            treasury_account=self.cash,
            reason="إلغاء العقد",
        )

        prep.refresh_from_db()
        self.assertEqual(prep.status, Prepayment.Status.COMPLETED)
        self.assertEqual(prep.remaining_balance, Decimal("0.00"))
        # الرد دخل الخزينة، والباقي غير المسترد شُطب على المصروف.
        self.assertEqual(gl_balance(self.company, "1000") - cash_before, Decimal("4000.00"))
        self.assertEqual(gl_balance(self.company, "6000") - expense_before, Decimal("6000.00"))
        # أصل المقدم صفر: لا يبقى رصيد على 1300.
        self.assertEqual(gl_balance(self.company, "1300"), Decimal("0.00"))
        # قيدا الإنهاء مرحّلان ومربوطان بالمصدر.
        self.assertTrue(JournalEntry.objects.filter(source_type="prepayment_termination").exists())

    def test_full_refund_leaves_no_write_off(self):
        prep = self._prep(total="6000", months=6)
        amortize_prepayment(prep, 2026, 1)
        cash_before = gl_balance(self.company, "1000")
        expense_before = gl_balance(self.company, "6000")
        terminate_prepayment(
            prep.pk,
            termination_date=datetime.date(2026, 2, 10),
            refund_amount=Decimal("5000"),
            treasury_account=self.cash,
        )
        prep.refresh_from_db()
        self.assertEqual(prep.status, Prepayment.Status.COMPLETED)
        self.assertEqual(gl_balance(self.company, "1000") - cash_before, Decimal("5000.00"))
        self.assertEqual(gl_balance(self.company, "6000") - expense_before, Decimal("0.00"))
        self.assertFalse(JournalEntry.objects.filter(source_type="prepayment_termination").exists())

    def test_refund_above_remaining_is_refused(self):
        prep = self._prep(total="6000", months=6)
        with self.assertRaisesMessage(ValidationError, "يتجاوز المتبقي"):
            terminate_prepayment(
                prep.pk,
                termination_date=datetime.date(2026, 1, 20),
                refund_amount=Decimal("7000"),
                treasury_account=self.cash,
            )
        prep.refresh_from_db()
        self.assertEqual(prep.status, Prepayment.Status.ACTIVE)

    def test_unwritten_remainder_is_refused(self):
        prep = self._prep(total="6000", months=6)
        with self.assertRaisesMessage(ValidationError, "لا يبقى معلّقًا"):
            terminate_prepayment(
                prep.pk,
                termination_date=datetime.date(2026, 1, 20),
                refund_amount=Decimal("1000"),
                write_off=False,
                treasury_account=self.cash,
            )

    def test_termination_in_closed_period_is_refused(self):
        prep = self._prep(total="6000", months=6)
        self._close_month(2026, 1)
        with self.assertRaisesMessage(ValidationError, "فترة محاسبية مفتوحة"):
            terminate_prepayment(
                prep.pk,
                termination_date=datetime.date(2026, 1, 20),
                refund_amount=Decimal("1000"),
                treasury_account=self.cash,
            )

    def test_terminated_prepayment_leaves_aging_and_reconciliation(self):
        from .services import prepayments_aging, prepayments_reconciliation

        prep = self._prep(total="6000", months=6)
        amortize_prepayment(prep, 2026, 1)
        terminate_prepayment(
            prep.pk,
            termination_date=datetime.date(2026, 2, 10),
            refund_amount=Decimal("5000"),
            treasury_account=self.cash,
        )
        aging = prepayments_aging(self.company, today=datetime.date(2026, 3, 1))
        self.assertFalse([row for row in aging["rows"] if row["id"] == prep.pk])
        recon = prepayments_reconciliation(self.company)
        row = [r for r in recon["rows"] if r["id"] == prep.pk][0]
        self.assertTrue(row["tied_out"])
        self.assertEqual(recon["difference"], "0.00")
        self.assertTrue(recon["balanced"])
        self.assertEqual(recon["totals"]["terminated_count"], 1)


class PrepaymentTaxAndCostCenterTests(_Base):
    """M-007: ضريبة المدخلات ومركز التكلفة على المصروف المقدم."""

    def setUp(self):
        super().setUp()
        self.cost_center = CostCenter.objects.create(company=self.company, code="CC-1", name="إدارة")
        self.vat = get_account(self.company, "2100")

    def _prep_with_tax(self):
        return record_prepayment(
            company=self.company,
            expense_account=self.expense,
            total_amount=Decimal("10000"),
            months=10,
            start_month=datetime.date(2026, 1, 1),
            description="تأمين سنوي",
            treasury_account=self.cash,
            record_date=datetime.date(2026, 1, 1),
            tax_amount=Decimal("1400"),
            cost_center=self.cost_center,
        )

    def test_input_vat_is_not_capitalised_on_the_asset(self):
        prep = self._prep_with_tax()
        # المدفوع للمورّد = الصافي + الضريبة، والضريبة على حساب الضريبة لا 1300.
        self.assertEqual(prep.record_transaction.amount, Decimal("11400.00"))
        self.assertEqual(gl_balance(self.company, "1300"), Decimal("10000.00"))
        self.assertEqual(gl_balance(self.company, "2100"), Decimal("1400.00"))
        # تمويل ٥٠٠٬٠٠٠ في setUp، ثم دفع ١١٬٤٠٠ (صافي + ضريبة).
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("488600.00"))
        self.assertEqual(prep.tax_amount, Decimal("1400.00"))
        self.assertEqual(prep.tax_account_id, self.vat.pk)

    def test_amortization_posts_net_only_and_carries_cost_center(self):
        prep = self._prep_with_tax()
        row = amortize_prepayment(prep, 2026, 1)
        self.assertEqual(row.amount, Decimal("1000.00"))
        expense_line = row.journal_entry.lines.get(account=self.expense)
        self.assertEqual(expense_line.debit, Decimal("1000.00"))
        self.assertEqual(expense_line.cost_center_id, self.cost_center.pk)
        # الضريبة لم تُستهلك: المتبقي على الأصل = الصافي فقط.
        self.assertEqual(prep.remaining_balance, Decimal("9000.00"))

    def test_termination_write_off_keeps_cost_center(self):
        prep = self._prep_with_tax()
        terminate_prepayment(
            prep.pk,
            termination_date=datetime.date(2026, 2, 10),
            refund_amount=Decimal("4000"),
            treasury_account=self.cash,
        )
        write_off = JournalEntry.objects.filter(source_type="prepayment_termination").get()
        expense_line = write_off.lines.get(account=self.expense)
        self.assertEqual(expense_line.debit, Decimal("6000.00"))
        self.assertEqual(expense_line.cost_center_id, self.cost_center.pk)

    def test_negative_tax_is_refused(self):
        with self.assertRaisesMessage(ValidationError, "لا يمكن أن تكون سالبة"):
            record_prepayment(
                company=self.company,
                expense_account=self.expense,
                total_amount=Decimal("1000"),
                months=2,
                start_month=datetime.date(2026, 1, 1),
                description="مقدم",
                treasury_account=self.cash,
                record_date=datetime.date(2026, 1, 1),
                tax_amount=Decimal("-10"),
            )
