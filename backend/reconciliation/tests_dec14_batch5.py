"""مراجعة 14/12 — الدفعة 5: حماية فترة المطابقة البنكية.

- المطابقة الأولى تُظهر بنود ما قبل الفترة معلّقةً (كانت غير مرئية،
  فالفرق لا يصل صفرًا أبدًا والمطابقة مستحيلة).
- استيراد CSV يحترم شهر المطابقة (كان يقبل يناير وأبريل في مطابقة مارس).
- رصيد افتتاحي لحساب بعملة أجنبية يُحوَّل لعملة الحساب لا يُقرأ كأنه أجنبي.
"""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from modules.tests import make_company
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_opening

from .models import BankReconciliation
from .services import (
    book_balance,
    complete_reconciliation,
    compute_summary,
    create_reconciliation,
    import_statement_csv,
    opening_outstanding,
    preview_statement_import,
)

MAPPING = {"date": "date", "description": "desc", "amount": "amount", "reference": "ref"}


class FirstReconciliationOpeningTests(TestCase):
    """(3) مطابقة أولى لشهر: بند دفتري قبل الفترة يظهر معلّقًا."""

    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك أول مطابقة",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        self.expense = get_account(self.company, "5000")
        # شيك صادر في فبراير لم يُقدَّم للبنك بعد (قبل فترة المطابقة).
        self.feb_entry = post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 2, 15),
            description="شيك صادر لم يُقدَّم",
            lines=[
                {"account": self.expense, "debit": Decimal("500")},
                {"account": get_account(self.company, "1010"), "credit": Decimal("500")},
            ],
            confirm_negative_treasury=True,
        )
        self.recon = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=2026,
            month=3,
            statement_balance=Decimal("0"),
            created_by=self.user,
        )
        self.start = datetime.date(2026, 3, 1)

    def test_opening_outstanding_lists_pre_period_entries(self):
        carried = opening_outstanding(self.company, self.bank, self.start)
        ids = [c["entry_id"] for c in carried]
        self.assertIn(self.feb_entry.pk, ids)
        row = [c for c in carried if c["entry_id"] == self.feb_entry.pk][0]
        self.assertEqual(row["amount"], Decimal("-500.00"))

    def test_first_reconciliation_can_reach_zero_difference(self):
        summary = compute_summary(self.recon)
        self.assertEqual(summary["book_balance"], Decimal("-500.00"))
        self.assertEqual(summary["difference"], Decimal("0.00"))
        self.assertTrue(summary["can_complete"], summary.get("blockers"))

    def test_treasury_opening_entry_is_not_listed_as_outstanding(self):
        # الرصيد الافتتاحي للحساب ليس بندًا معلّقًا — هو نقطة البداية.
        other = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك برصيد افتتاحي",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("1000"),
        )
        entry = post_treasury_opening(other, user=self.user, entry_date=datetime.date(2026, 1, 5))
        carried = opening_outstanding(self.company, other, self.start)
        self.assertNotIn(entry.pk, [c["entry_id"] for c in carried])


class CsvPeriodTests(TestCase):
    """(4) استيراد كشف CSV لا يقبل بنودًا خارج شهر المطابقة."""

    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك CSV",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        self.recon = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=2026,
            month=3,
            statement_balance=Decimal("0"),
            created_by=self.user,
        )

    def _csv(self, *dates):
        lines = ["date,desc,amount,ref"]
        for i, d in enumerate(dates, start=1):
            lines.append(f"{d},بند {i},100,REF-{i}")
        return "\n".join(lines)

    def test_preview_flags_out_of_period_rows(self):
        # ب-٦: يناير بلا مطابقة يدخل مطابقة مارس (مدى متعدد الشهور)،
        # وأبريل بعد نهاية المدى وحده خطأ.
        preview = preview_statement_import(
            self.recon, self._csv("2026-01-10", "2026-03-10", "2026-04-02"), mapping=MAPPING
        )
        self.assertEqual(len(preview["rows"]), 2)
        self.assertEqual(preview["error_rows"], 1)
        joined = " ".join(e["error"] for e in preview["errors"])
        self.assertIn("خارج فترة المطابقة", joined)

    def test_import_refuses_out_of_period_rows(self):
        with self.assertRaisesMessage(ValueError, "خارج فترة المطابقة"):
            import_statement_csv(self.recon, self._csv("2026-04-10", "2026-03-10"), mapping=MAPPING, user=self.user)
        self.assertEqual(self.recon.statement_lines.count(), 0)

    def test_import_accepts_boundary_dates(self):
        last = calendar.monthrange(2026, 3)[1]
        self.recon.statement_balance = Decimal("0")
        self.recon.save(update_fields=["statement_balance"])
        import_statement_csv(
            self.recon,
            self._csv("2026-03-01", f"2026-03-{last:02d}"),
            mapping=MAPPING,
            user=self.user,
        )
        self.assertEqual(self.recon.statement_lines.count(), 2)


class ForeignOpeningBalanceTests(TestCase):
    """(7) الافتتاحي الأساسي لا يُقرأ كأنه بعملة الحساب الأجنبية."""

    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.usd = get_or_create_currency("USD")
        ExchangeRate.objects.create(
            company=self.company,
            currency=self.usd,
            rate_date=datetime.date(2026, 1, 1),
            rate=Decimal("27"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك الدولار",
            kind=TreasuryAccount.Kind.BANK,
            currency=self.usd,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("4050"),
            opening_amount_fc=Decimal("150"),
            opening_rate=Decimal("27"),
        )
        post_treasury_opening(self.bank, user=self.user, entry_date=datetime.date(2026, 1, 1))

    def test_opening_balance_is_converted_to_account_currency(self):
        balance = book_balance(self.company, self.bank, datetime.date(2026, 3, 31))
        self.assertEqual(balance, Decimal("150.00"))

    def test_reconciliation_shows_the_converted_opening(self):
        recon = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=2026,
            month=3,
            statement_balance=Decimal("150"),
            created_by=self.user,
        )
        summary = compute_summary(recon)
        self.assertEqual(summary["book_balance"], Decimal("150.00"))
        self.assertEqual(summary["difference"], Decimal("0.00"))


class CompletedReconciliationProtectsItsMonthTests(TestCase):
    """(11) مطابقة مكتملة تحمي شهرها من قيد رجعي."""

    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك مقفول",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        self.expense = get_account(self.company, "5000")
        self.recon = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=2026,
            month=3,
            statement_balance=Decimal("0"),
            created_by=self.user,
        )
        complete_reconciliation(self.recon, user=self.user)
        self.recon.refresh_from_db()
        self.assertEqual(self.recon.status, BankReconciliation.Status.COMPLETED)

    def _post(self, day):
        return post_journal(
            company=self.company,
            entry_date=day,
            description="قيد اختبار",
            lines=[
                {"account": self.expense, "debit": Decimal("100")},
                {"account": get_account(self.company, "1010"), "credit": Decimal("100")},
            ],
            confirm_negative_treasury=True,
        )

    def test_backdated_entry_inside_completed_month_is_refused(self):
        with self.assertRaisesMessage(ValueError, "مطابقة بنكية مكتملة"):
            self._post(datetime.date(2026, 3, 15))

    def test_entry_outside_the_month_is_allowed(self):
        entry = self._post(datetime.date(2026, 4, 2))
        self.assertIsNotNone(entry.pk)

    def test_reopening_the_reconciliation_allows_the_entry(self):
        from .services import reopen_reconciliation

        reopen_reconciliation(self.recon, user=self.user)
        self.recon.refresh_from_db()
        self.assertEqual(self.recon.status, BankReconciliation.Status.DRAFT)
        entry = self._post(datetime.date(2026, 3, 15))
        self.assertIsNotNone(entry.pk)
