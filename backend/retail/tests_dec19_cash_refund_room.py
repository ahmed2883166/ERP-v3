"""MH-002 — سقف الرد النقدي = المحصَّل نقديًا فقط.

فاتورة مختلطة (400 نقدي + 600 بنك) كان سقف ردها النقدي 1000، فيُرد كامل
قيمتها نقدًا من الدرج مقابل تحصيل بنكي: نقد خرج ولم يدخل. البنك يرد على
حسابه، والدرج يرد ما دخل فيه فقط.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from retail.models import SalesInvoice, SalesPayment, SalesReturn
from retail.services import _sales_return_cash_refund_room
from retail.tests import make_company
from treasury.models import TreasuryAccount


class CashRefundRoomTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
        )

    def _invoice(self, payments):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.MIXED,
            total=Decimal("1000"),
            subtotal=Decimal("1000"),
        )
        for method, account, amount in payments:
            SalesPayment.objects.create(invoice=invoice, treasury_account=account, method=method, amount=amount)
        return invoice

    def _return(self, invoice):
        return SalesReturn(
            company=self.company,
            branch=self.branch,
            sales_invoice=invoice,
            treasury_account=self.cash,
            return_date=datetime.date.today(),
        )

    def test_mixed_invoice_only_refunds_what_came_in_cash(self):
        invoice = self._invoice([("CASH", self.cash, Decimal("400")), ("BANK", self.bank, Decimal("600"))])
        room = _sales_return_cash_refund_room(self.company, self._return(invoice))
        self.assertEqual(room, Decimal("400.00"))

    def test_all_cash_invoice_still_refunds_in_full(self):
        invoice = self._invoice([("CASH", self.cash, Decimal("1000"))])
        room = _sales_return_cash_refund_room(self.company, self._return(invoice))
        self.assertEqual(room, Decimal("1000.00"))

    def test_all_bank_invoice_refunds_nothing_from_the_drawer(self):
        invoice = self._invoice([("BANK", self.bank, Decimal("1000"))])
        room = _sales_return_cash_refund_room(self.company, self._return(invoice))
        self.assertEqual(room, Decimal("0.00"))
