"""بند ٣٣: رسوم ارتداد واحدة لكل ارتداد، وبسقف مبلغ الشيك."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.models import Supplier
from treasury.models import TreasuryAccount

from .models import Cheque
from .services import bounce_cheque, charge_bounce_fee, create_cheque


class BounceFeeGuardsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك بند ٣٣",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )
        cls.supplier = Supplier.objects.create(
            company=cls.company, name="مورّد بند ٣٣", opening_balance=Decimal("10000")
        )

    def _bounced(self, number="CH-B33", amount="10000"):
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=self.today - datetime.timedelta(days=20),
            due_date=self.today - datetime.timedelta(days=10),
            supplier=self.supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        bounce_cheque(
            cheque,
            user=self.user,
            reason="رصيد غير كافٍ",
            bounce_date=self.today - datetime.timedelta(days=5),
        )
        cheque.refresh_from_db()
        return cheque

    def test_fee_is_capped_by_the_cheque_amount(self):
        cheque = self._bounced()
        with self.assertRaises(ValueError) as ctx:
            charge_bounce_fee(cheque, amount=Decimal("12000"), treasury_account=self.bank, user=self.user)
        self.assertIn("أكبر من مبلغ الشيك", str(ctx.exception))

    def test_second_fee_on_the_same_bounce_is_rejected_even_with_another_date(self):
        cheque = self._bounced(number="CH-B33-D")
        charge_bounce_fee(
            cheque,
            amount=Decimal("200"),
            treasury_account=self.bank,
            fee_date=cheque.bounced_date + datetime.timedelta(days=1),
            user=self.user,
        )
        # نفس الارتداد بتاريخ حركة مختلف — كان يمرّ ويخصم المصروف مرتين.
        with self.assertRaises(ValueError) as ctx:
            charge_bounce_fee(
                cheque,
                amount=Decimal("200"),
                treasury_account=self.bank,
                fee_date=cheque.bounced_date + datetime.timedelta(days=2),
                user=self.user,
            )
        self.assertIn("رسوم ارتداد مسجَّلة بالفعل", str(ctx.exception))
