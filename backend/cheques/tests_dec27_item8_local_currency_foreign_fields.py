"""بند ٨ — عملة الشركة كانت تتجاهل الحقول الأجنبية بصمت.

`_resolve_cheque_currency` كانت ترجع (None, None, None) لما تكون عملة الشيك
هي عملة الشركة، فيُدخل المستخدم مبلغًا بعملة أخرى أو سعر صرف ويُحفظ الشيك
بلا أثر لهما — ورقة تقول إنها أجنبية والبرنامج يعاملها محلية بلا كلمة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.services import create_fiscal_year, get_or_create_currency
from modules.tests import make_company
from partners.services import create_customer_with_opening
from treasury.models import TreasuryAccount

from .models import Cheque
from .services import create_cheque


class LocalCurrencyForeignFieldsTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.today = datetime.date.today()
        create_fiscal_year(self.company, self.today.year)
        self.customer = create_customer_with_opening(company=self.company, name="عميل محلي", opening_balance=0)
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك محلي",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            current_balance=Decimal("0"),
        )

    def _cheque(self, **extra):
        payload = {
            "company": self.company,
            "kind": Cheque.Kind.RECEIVED,
            "cheque_number": "CH-LOC-1",
            "bank_name": "بنك مصر",
            "amount": Decimal("1000"),
            "issue_date": self.today,
            "due_date": self.today + datetime.timedelta(days=10),
            "customer": self.customer,
            "treasury_account": self.bank,
            "branch": self.branch,
            "created_by": self.user,
            "allocate_to_balance": True,
        }
        payload.update(extra)
        return create_cheque(**payload)

    def test_foreign_amount_with_local_currency_is_refused(self):
        with self.assertRaisesMessage(ValueError, "عملة الشيك هي عملة الشركة"):
            self._cheque(currency=self.company.currency, amount_fc=Decimal("100"))

    def test_exchange_rate_with_local_currency_is_refused(self):
        with self.assertRaisesMessage(ValueError, "عملة الشيك هي عملة الشركة"):
            self._cheque(currency=self.company.currency, exchange_rate=Decimal("31"))

    def test_foreign_currency_without_rate_or_foreign_amount_is_refused(self):
        usd = get_or_create_currency("USD")
        with self.assertRaisesMessage(ValueError, "المبلغ بعملة الشيك أو سعر الصرف"):
            self._cheque(currency=usd)

    def test_foreign_currency_with_amount_and_rate_is_stored(self):
        usd = get_or_create_currency("USD")
        cheque = self._cheque(
            currency=usd, amount=Decimal("31000"), amount_fc=Decimal("1000"), exchange_rate=Decimal("31")
        )
        cheque.refresh_from_db()
        self.assertEqual(cheque.currency_id, usd.pk)
        self.assertEqual(cheque.amount_fc, Decimal("1000.00"))
        self.assertEqual(cheque.exchange_rate, Decimal("31.000000"))

    def test_local_cheque_without_foreign_fields_still_works(self):
        cheque = self._cheque(currency=self.company.currency)
        self.assertIsNone(cheque.currency_id)
        self.assertIsNone(cheque.amount_fc)
