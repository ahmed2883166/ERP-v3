"""دفعة ٢ خزينة: ب-٦ مطابقة متعددة الشهور، جديد٤ وسيط بعد ارتداد، ب-٨ استثناءات."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from cheques.models import Cheque
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.models import Supplier
from treasury.models import TreasuryAccount

from .services import (
    add_statement_line,
    book_items,
    complete_reconciliation,
    compute_summary,
    create_reconciliation,
    documents_without_entries,
    match_statement_line,
)


class Fix2ReconciliationTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك دفعة ٢",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )

    def _recon(self, year, month, balance="0"):
        return create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=year,
            month=month,
            statement_balance=Decimal(balance),
            created_by=self.user,
        )

    def _entry(self, day, amount="500"):
        return post_journal(
            company=self.company,
            entry_date=day,
            description="حركة بنكية",
            lines=[
                {"account": self.bank.account, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": get_account(self.company, "3100"), "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            created_by=self.user,
        )

    def test_gap_month_lines_enter_later_reconciliation_and_complete(self):
        # ب-٦: ديسمبر مكتمل، يناير بلا مطابقة، فبراير تُدخل بنود يناير
        # وفبراير معًا وتكتمل — مطابقة مدى متعدد الشهور دفعة واحدة.
        december = self._recon(2025, 12)
        complete_reconciliation(december, user=self.user)
        january_entry = self._entry(datetime.date(2026, 1, 10), "500")
        february_entry = self._entry(datetime.date(2026, 2, 10), "300")
        february = self._recon(2026, 2, "800")
        jan_line = add_statement_line(
            recon=february, line_date=datetime.date(2026, 1, 10), description="يناير", amount=Decimal("500")
        )
        feb_line = add_statement_line(
            recon=february, line_date=datetime.date(2026, 2, 10), description="فبراير", amount=Decimal("300")
        )
        match_statement_line(recon=february, line=jan_line, journal_entry=january_entry, user=self.user)
        match_statement_line(recon=february, line=feb_line, journal_entry=february_entry, user=self.user)
        summary = compute_summary(february)
        self.assertEqual(summary["difference"], Decimal("0.00"))
        self.assertEqual(summary["blockers"], [])
        complete_reconciliation(february, user=self.user)
        february.refresh_from_db()
        self.assertEqual(february.status, "COMPLETED")

    def test_line_in_month_with_own_reconciliation_is_refused(self):
        january = self._recon(2026, 1)
        complete_reconciliation(january, user=self.user)
        self._recon(2026, 2)  # مسودة فبراير
        march = self._recon(2026, 3)
        with self.assertRaises(ValueError):
            add_statement_line(
                recon=march, line_date=datetime.date(2026, 2, 10), description="فبراير", amount=Decimal("100")
            )
        with self.assertRaises(ValueError):
            add_statement_line(
                recon=march, line_date=datetime.date(2026, 1, 10), description="قبل المكتملة", amount=Decimal("100")
            )

    def test_post_dated_interim_stays_excluded_after_bounce(self):
        # جديد٤: بعد ارتداد مؤجل ومحو إصداره لا يعود الزوج وعكساه بنودًا.
        today = datetime.date.today()
        create_fiscal_year(self.company, today.year)
        create_fiscal_year(self.company, today.year + 1)
        self.company.post_dated_cheques_enabled = True
        self.company.save(update_fields=["post_dated_cheques_enabled"])
        self.bank.opening_balance = Decimal("50000")
        self.bank.current_balance = Decimal("50000")
        self.bank.save(update_fields=["opening_balance", "current_balance"])
        supplier = Supplier.objects.create(company=self.company, name="مورّد جديد٤", opening_balance=Decimal("10000"))
        from cheques.services import bounce_cheque, create_cheque

        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="F2-INT",
            bank_name="بنك مصر",
            amount=Decimal("10000"),
            issue_date=today,
            due_date=today + datetime.timedelta(days=30),
            supplier=supplier,
            treasury_account=self.bank,
            created_by=self.user,
        )
        self.assertTrue(cheque.post_dated_issue_entry_ids)
        bounce_cheque(cheque, user=self.user, reason="ارتداد")
        cheque.refresh_from_db()
        self.assertIsNone(cheque.post_dated_issue_payment_id)
        start = today.replace(day=1)
        end = (start + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
        items = book_items(self.company, self.bank, start, end)
        amounts = [i["amount"] for i in items]
        self.assertNotIn(Decimal("10000.00"), amounts)
        self.assertNotIn(Decimal("-10000.00"), amounts)

    def test_exceptions_include_prior_deposit_and_issued_cheque(self):
        # ب-٨: مودع الشهر السابق ما زال ظاهرًا، والصادر المستحق بلا قيد ظاهر.
        Cheque.objects.create(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="F2-R",
            bank_name="بنك",
            amount=Decimal("700"),
            issue_date=datetime.date(2026, 1, 5),
            due_date=datetime.date(2026, 1, 20),
            status=Cheque.Status.UNDER_COLLECTION,
            deposit_date=datetime.date(2026, 1, 15),
            treasury_account=self.bank,
        )
        Cheque.objects.create(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="F2-I",
            bank_name="بنك",
            amount=Decimal("900"),
            issue_date=datetime.date(2026, 1, 5),
            due_date=datetime.date(2026, 2, 1),
            status=Cheque.Status.DUE,
            treasury_account=self.bank,
        )
        rows = documents_without_entries(self.company, self.bank, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))
        docs = {row["document"] for row in rows}
        self.assertIn("شيك وارد F2-R", docs)
        self.assertIn("شيك صادر F2-I", docs)
