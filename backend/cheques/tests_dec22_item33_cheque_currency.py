"""بند ٣٣ (متوسط) — عملة الشيك وسعر صرفه وقيمته بعملته.

من التقرير النهائي: «نموذج Cheque بلا currency/exchange_rate/amount_fc؛
العملة الأجنبية على سطور التخصيص فقط» — فلا يعرف مستند الشيك عملته ولا
سعره، ولا يمكن تسجيل شيك أجنبي بلا فاتورة تحمل قيمته.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from cheques.models import Cheque
from cheques.services import create_cheque
from core.services import create_fiscal_year, get_or_create_currency
from modules.tests import make_company
from partners.services import create_customer_with_opening
from treasury.models import TreasuryAccount
from accounting.services import get_account


class ChequeCurrencyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك دولار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            current_balance=Decimal("100000"),
        )
        cls.usd = get_or_create_currency("USD")
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل دولار", opening_balance=0)

    def _cheque(self, **extra):
        payload = {
            "company": self.company,
            "kind": Cheque.Kind.RECEIVED,
            "cheque_number": "CH-FC-1",
            "bank_name": "بنك مصر",
            "amount": Decimal("31000"),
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

    def test_foreign_cheque_stores_currency_rate_and_foreign_amount(self):
        cheque = self._cheque(currency=self.usd, exchange_rate=Decimal("31"), amount_fc=Decimal("1000"))
        cheque.refresh_from_db()
        self.assertEqual(cheque.currency_id, self.usd.pk)
        self.assertEqual(cheque.amount_fc, Decimal("1000.00"))
        self.assertEqual(cheque.exchange_rate, Decimal("31.000000"))
        self.assertEqual(cheque.amount, Decimal("31000.00"))

    def test_rate_is_derived_when_only_foreign_amount_is_given(self):
        cheque = self._cheque(currency=self.usd, amount_fc=Decimal("1000"))
        cheque.refresh_from_db()
        self.assertEqual(cheque.exchange_rate, Decimal("31.000000"))

    def test_inconsistent_rate_is_refused(self):
        with self.assertRaises(ValueError):
            self._cheque(currency=self.usd, exchange_rate=Decimal("30"), amount_fc=Decimal("1000"))

    def test_foreign_amount_without_currency_is_refused(self):
        with self.assertRaises(ValueError):
            self._cheque(amount_fc=Decimal("1000"))

    def test_local_cheque_keeps_no_foreign_fields(self):
        cheque = self._cheque(currency=None)
        cheque.refresh_from_db()
        self.assertIsNone(cheque.currency_id)
        self.assertIsNone(cheque.amount_fc)
