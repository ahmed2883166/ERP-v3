"""بند ٢٣ (٢٥ كانون الأول): قبض عميل بعملة أجنبية.

من إعادة الفحص على e54aa31d: قبض 31,000 بعملة USD وسعر 31 كان يرد 400
«حقل غير معروف» — المستند لا يوصف بعملته ولا بسعره، فيُقيَّد كل قبض
بالعملة الأساسية وحده. هنا: الحقلان يُقبلان، والأساسي يُشتق من الأجنبي،
والتناقض يُرفض.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.models import Currency
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.services import create_customer_with_opening
from retail.services import create_customer_receipt
from treasury.models import TreasuryAccount


class CustomerReceiptCurrencyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك بند ٢٣",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل عملة", opening_balance=0)
        cls.usd = Currency.objects.create(code="USD", name_ar="دولار", name_en="US Dollar", symbol="$")

    def _receipt(self, **overrides):
        row = {
            "company": self.company,
            "branch": self.branch,
            "customer": self.customer,
            "treasury_account": self.bank,
            "receipt_date": self.today,
            "created_by": self.user,
        }
        row.update(overrides)
        return create_customer_receipt(**row)

    def test_foreign_receipt_derives_the_base_amount_from_the_foreign_one(self):
        receipt = self._receipt(amount_fc=Decimal("1000"), currency=self.usd, exchange_rate=Decimal("31"))
        self.assertEqual(receipt.amount, Decimal("31000.00"))
        self.assertEqual(receipt.amount_fc, Decimal("1000.00"))
        self.assertEqual(receipt.exchange_rate, Decimal("31.000000"))
        self.assertEqual(receipt.currency_id, self.usd.pk)
        self.assertEqual(receipt.treasury_transaction.amount, Decimal("31000.00"))

    def test_base_and_foreign_amounts_must_agree(self):
        with self.assertRaisesMessage(ValueError, "ولا يساوي المبلغ"):
            self._receipt(
                amount=Decimal("30000"), amount_fc=Decimal("1000"), currency=self.usd, exchange_rate=Decimal("31")
            )

    def test_rate_or_foreign_amount_without_currency_is_refused(self):
        with self.assertRaisesMessage(ValueError, "حدد عملة القبض"):
            self._receipt(amount=Decimal("31000"), exchange_rate=Decimal("31"))

    def test_local_receipt_is_unchanged(self):
        receipt = self._receipt(amount=Decimal("5000"))
        self.assertIsNone(receipt.currency_id)
        self.assertIsNone(receipt.exchange_rate)
        self.assertIsNone(receipt.amount_fc)
        self.assertEqual(receipt.amount, Decimal("5000.00"))
