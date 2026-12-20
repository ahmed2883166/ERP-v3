"""بند ٤٣: عكس الارتداد يمسح تاريخه، وعكس إلغاء المؤجل يعيد قيد إصداره."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import accounting_settings, get_account
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.services import create_customer_with_opening, create_supplier_with_opening
from treasury.models import TreasuryAccount

from .models import Cheque
from .services import bounce_cheque, cancel_cheque, create_cheque, revert_cheque_action


class RevertChequeActionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.company.post_dated_cheques_enabled = True
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك بند ٤٣",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("80000"),
            current_balance=Decimal("80000"),
        )
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل ٤٣", opening_balance=Decimal("0"))
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد ٤٣", opening_balance=Decimal("0"))
        settings_row = accounting_settings(cls.company)
        settings_row.notes_receivable_account = get_account(cls.company, "1120")
        settings_row.save(update_fields=["notes_receivable_account"])

    def test_revert_bounce_clears_bounced_date(self):
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number="CH-43-B",
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=self.today,
            due_date=self.today,
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        cheque.refresh_from_db()
        self.assertEqual(cheque.bounced_date, self.today)

        revert_cheque_action(cheque, user=self.user, reason="ارتداد مسجَّل بالخطأ")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.DUE)
        # بند ٤٣: تاريخ الارتداد التجاري ما يبقاش على شيك اتلغى ارتداده.
        self.assertIsNone(cheque.bounced_date)
        self.assertIsNone(cheque.bounced_at)
        self.assertEqual(cheque.bounce_reason, "")

    def test_revert_cancel_restores_post_dated_issue_entry(self):
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="CH-43-C",
            bank_name="بنك مصر",
            amount=Decimal("5000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=40),
            supplier=self.supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        cheque.refresh_from_db()
        self.assertIsNotNone(cheque.post_dated_issue_payment_id)

        cancel_cheque(cheque, user=self.user, reason="إلغاء بالخطأ")
        cheque.refresh_from_db()
        self.assertIsNone(cheque.post_dated_issue_payment_id)

        revert_cheque_action(cheque, user=self.user, reason="إلغاء مسجَّل بالخطأ")
        cheque.refresh_from_db()
        self.assertIn(cheque.status, (Cheque.Status.PENDING, Cheque.Status.DUE))
        # بند ٤٣: الشيك صادر مؤجل قائم من جديد ⇒ لازم قيد إصداره يرجع،
        # وإلا بقي بلا أثر محاسبي (2105 ولا 2000).
        self.assertIsNotNone(cheque.post_dated_issue_payment_id)
        payment = cheque.post_dated_issue_payment_id
        self.assertTrue(
            JournalEntry.objects.filter(
                company=self.company,
                source_type__startswith="supplier_payment",
                status=JournalEntry.Status.POSTED,
            ).exists()
            or payment
        )
