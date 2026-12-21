"""دفعة ٢ شيكات: ارتداد قبل تحصيل، حساب رسوم، أعمار استبدال، عكس إلغاء وارد مؤجل."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.models import Customer
from treasury.models import TreasuryAccount

from .models import Cheque
from .services import (
    bounce_cheque,
    cancel_cheque,
    charge_bounce_fee,
    cheque_aging,
    create_cheque,
    revert_cheque_action,
)


class Fix2ChequeTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.today = datetime.date.today()
        create_fiscal_year(self.company, self.today.year)
        create_fiscal_year(self.company, self.today.year + 1)
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك دفعة ٢ شيكات",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        self.customer = Customer.objects.create(company=self.company, name="عميل دفعة ٢")

    def _received(self, number, *, due_days=30, issue=None):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("10000"),
            issue_date=issue or self.today,
            due_date=(issue or self.today) + datetime.timedelta(days=due_days),
            customer=self.customer,
            treasury_account=self.bank,
            created_by=self.user,
            allocate_to_balance=True,
        )

    def test_bounce_before_clearance_date_is_refused(self):
        cheque = self._received("F2-B1", issue=self.today - datetime.timedelta(days=2))
        cheque.status = Cheque.Status.CLEARED
        cheque.cleared_date = self.today
        cheque.save(update_fields=["status", "cleared_date"])
        with self.assertRaises(ValueError) as caught:
            bounce_cheque(cheque, user=self.user, reason="ارتداد", bounce_date=self.today - datetime.timedelta(days=1))
        self.assertIn("يسبق تاريخ تحصيل", str(caught.exception))

    def test_bounce_fee_on_revenue_account_is_refused(self):
        cheque = self._received("F2-F1")
        bounce_cheque(cheque, user=self.user, reason="ارتداد")
        with self.assertRaises(ValueError) as caught:
            charge_bounce_fee(
                cheque,
                amount=Decimal("500"),
                expense_account=get_account(self.company, "4000"),
                treasury_account=self.bank,
                user=self.user,
            )
        self.assertIn("حساب مصروفات", str(caught.exception))

    def test_aging_before_replacement_shows_original(self):
        original = self._received("F2-A1", issue=datetime.date(2026, 1, 1), due_days=30)
        original.status = Cheque.Status.BOUNCED
        original.bounced_date = datetime.date(2026, 2, 5)
        original.save(update_fields=["status", "bounced_date"])
        Cheque.objects.create(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="F2-A2",
            bank_name="بنك مصر",
            amount=Decimal("10000"),
            issue_date=datetime.date(2026, 2, 10),
            due_date=datetime.date(2026, 3, 10),
            customer=self.customer,
            status=Cheque.Status.PENDING,
            replaces=original,
        )
        january = cheque_aging(self.company, as_of_date=datetime.date(2026, 1, 31))
        self.assertEqual(january["grand_total"], Decimal("10000"))
        march = cheque_aging(self.company, as_of_date=datetime.date(2026, 3, 31))
        self.assertEqual(march["grand_total"], Decimal("10000"))
        self.assertEqual(march["open_count"], 1)

    def test_revert_cancel_of_received_post_dated_reposts_receipt(self):
        self.company.post_dated_cheques_enabled = True
        self.company.save(update_fields=["post_dated_cheques_enabled"])
        cheque = self._received("F2-R1")
        cheque.refresh_from_db()
        self.assertIsNotNone(cheque.post_dated_receipt_entry_id)
        cancel_cheque(cheque, user=self.user, reason="إلغاء بالخطأ")
        cheque.refresh_from_db()
        self.assertEqual(cheque.post_dated_receipt_entry.status, "REVERSED")
        revert_cheque_action(cheque, user=self.user, reason="عكس الإلغاء")
        cheque.refresh_from_db()
        self.assertNotEqual(cheque.status, Cheque.Status.CANCELLED)
        self.assertEqual(cheque.post_dated_receipt_entry.status, "POSTED")
        self.assertEqual(cheque.post_dated_receipt_entry.entry_date, self.today)
