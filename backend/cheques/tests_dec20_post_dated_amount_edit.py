"""بند 40: تعديل مبلغ شيك مؤجل رُحّل قيد إصداره يترك فرقًا دائمًا في 2105."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.models import Supplier
from treasury.models import TreasuryAccount

from .models import Cheque
from .services import assert_amount_edit_allowed, create_cheque


class PostDatedAmountEditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        create_fiscal_year(cls.company, cls.today.year + 1)
        cls.company.post_dated_cheques_enabled = True
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك بند ٤٠",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        cls.supplier = Supplier.objects.create(
            company=cls.company, name="مورّد بند ٤٠", opening_balance=Decimal("10000")
        )

    def _post_dated(self, number="PD-B40", amount="10000"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=30),
            supplier=self.supplier,
            treasury_account=self.bank,
            created_by=self.user,
        )

    def test_amount_change_rejected_after_issue_posted(self):
        cheque = self._post_dated()
        with self.assertRaises(ValueError) as ctx:
            assert_amount_edit_allowed(cheque, Decimal("12000"))
        self.assertIn("2105", str(ctx.exception))
        # نفس المبلغ ليس تعديلًا: لا يُرفض.
        assert_amount_edit_allowed(cheque, Decimal("10000"))

    def test_amount_change_allowed_for_cheque_without_issue_entry(self):
        self.company.post_dated_cheques_enabled = False
        self.company.save(update_fields=["post_dated_cheques_enabled"])
        plain = self._post_dated(number="PD-B40-3")
        self.assertIsNone(plain.post_dated_issue_payment_id)
        assert_amount_edit_allowed(plain, Decimal("12000"))
        self.assertEqual(plain.status, Cheque.Status.PENDING)
