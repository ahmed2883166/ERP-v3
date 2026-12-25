"""دفعة 3 (متوسطة) — شيكات: أعمار الاستبدال، تسلسل الارتداد، رسوم، مؤجل."""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounting.services import accounting_settings, get_account, reverse_journal
from cheques import post_dated
from cheques.models import Cheque
from cheques.services import bounce_cheque, cancel_cheque, charge_bounce_fee, cheque_aging, create_cheque
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening, create_supplier_with_opening
from retail.tests import make_company
from treasury.models import TreasuryAccount


class Fix3ChequeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        for year in (self.today.year - 1, self.today.year, self.today.year + 1):
            create_fiscal_year(self.company, year)
        self.customer = create_customer_with_opening(
            company=self.company, name="عميل دفعة3", opening_balance=Decimal("100000")
        )
        self.supplier = create_supplier_with_opening(
            company=self.company, name="مورد دفعة3", opening_balance=Decimal("100000")
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك دفعة3",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            branch=self.branch,
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )

    def _received(self, number, issue, due, amount="30000"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=issue,
            due_date=due,
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def test_aging_replaced_original_visible_before_replacement(self):
        jan = datetime.date(self.today.year, 1, 10)
        feb = datetime.date(self.today.year, 2, 10)
        original = self._received("F3-1", jan, jan + datetime.timedelta(days=20))
        replacement = self._received("F3-2", feb, feb + datetime.timedelta(days=20))
        original.status = Cheque.Status.BOUNCED
        original.save(update_fields=["status"])
        replacement.replaces = original
        replacement.save(update_fields=["replaces"])
        before = cheque_aging(self.company, as_of_date=datetime.date(self.today.year, 1, 31))
        self.assertEqual(before["grand_total"], Decimal("30000"))
        after = cheque_aging(self.company, as_of_date=datetime.date(self.today.year, 2, 28))
        self.assertEqual(after["grand_total"], Decimal("30000"))
        self.assertEqual(after["open_count"], 1)

    def test_bounce_before_clearance_date_refused(self):
        cheque = self._received(
            "F3-3", self.today - datetime.timedelta(days=30), self.today - datetime.timedelta(days=20)
        )
        cheque.status = Cheque.Status.CLEARED
        cheque.cleared_date = self.today - datetime.timedelta(days=5)
        cheque.cleared_at = timezone.now()
        cheque.save(update_fields=["status", "cleared_date", "cleared_at"])
        with self.assertRaises(ValueError) as caught:
            bounce_cheque(cheque, user=self.user, reason="ارتداد", bounce_date=self.today - datetime.timedelta(days=10))
        self.assertIn("يسبق تاريخ تحصيل/صرف الشيك", str(caught.exception))

    def test_bounce_fee_revenue_account_refused(self):
        cheque = self._received(
            "F3-4", self.today - datetime.timedelta(days=10), self.today - datetime.timedelta(days=5)
        )
        cheque.status = Cheque.Status.BOUNCED
        cheque.bounced_date = self.today
        cheque.action_date = self.today
        cheque.save(update_fields=["status", "bounced_date", "action_date"])
        with self.assertRaises(ValueError) as caught:
            charge_bounce_fee(
                cheque,
                amount=Decimal("500"),
                expense_account=get_account(self.company, "4000"),
                treasury_account=self.bank,
                user=self.user,
            )
        self.assertIn("يجب أن يكون حساب مصروفات", str(caught.exception))

    def _enable_post_dated(self):
        self.company.post_dated_cheques_enabled = True
        self.company.save(update_fields=["post_dated_cheques_enabled"])
        settings_row = accounting_settings(self.company)
        settings_row.notes_receivable_account = get_account(self.company, "1120")
        settings_row.save(update_fields=["notes_receivable_account"])

    def test_due_today_received_gets_receipt_entry(self):
        self._enable_post_dated()
        cheque = self._received("F3-5", self.today, self.today, amount="10000")
        cheque.refresh_from_db()
        self.assertIsNotNone(cheque.post_dated_receipt_entry_id)

    def test_recollect_receipt_entry_dated_at_recollection(self):
        self._enable_post_dated()
        issue = self.today - datetime.timedelta(days=40)
        cheque = self._received("F3-6", issue, self.today + datetime.timedelta(days=10), amount="10000")
        cheque.refresh_from_db()
        self.assertIsNotNone(cheque.post_dated_receipt_entry_id)
        reverse_journal(cheque.post_dated_receipt_entry, created_by=self.user)
        entry = post_dated.ensure_receipt_entry(cheque, user=self.user, entry_date=self.today)
        self.assertEqual(entry.entry_date, self.today)

    def test_cancel_post_dated_undo_dated_at_cancel_date(self):
        self._enable_post_dated()
        issue = self.today - datetime.timedelta(days=10)
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="F3-7",
            bank_name="بنك مصر",
            amount=Decimal("10000"),
            issue_date=issue,
            due_date=self.today + datetime.timedelta(days=20),
            supplier=self.supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        cheque.refresh_from_db()
        interim = cheque.post_dated_interim_entry
        self.assertIsNotNone(interim)
        cancel_date = self.today - datetime.timedelta(days=5)
        cancel_cheque(cheque, user=self.user, reason="إلغاء", cancel_date=cancel_date)
        reversal = interim.reversals.first()
        self.assertIsNotNone(reversal)
        self.assertEqual(reversal.entry_date, cancel_date)

    def test_bounce_fee_charged_to_customer_debits_receivables(self):
        cheque = self._received(
            "F3-8", self.today - datetime.timedelta(days=10), self.today - datetime.timedelta(days=5)
        )
        cheque.status = Cheque.Status.BOUNCED
        cheque.bounced_date = self.today
        cheque.action_date = self.today
        cheque.save(update_fields=["status", "bounced_date", "action_date"])
        movement = charge_bounce_fee(
            cheque,
            amount=Decimal("500"),
            treasury_account=self.bank,
            user=self.user,
            charge_to_customer=True,
        )
        lines = {line.account.code: line for line in movement.journal_entry.lines.all()}
        self.assertEqual(lines["1100"].debit, Decimal("500"))
        self.assertEqual(lines["1010"].credit, Decimal("500"))
