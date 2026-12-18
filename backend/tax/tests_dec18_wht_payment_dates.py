"""تاريخ سداد تسوية خصم المنبع (WHT #3): لا مستقبل ولا قبل نهاية الفترة.

كان السداد بتاريخ 2027-06-01 يُقبل PAID، وسداد قبل فاتورة الخصم يُقبل —
فيصير 2130 مدينًا قبل وجود الالتزام، أو يُخرج نقدًا لتاريخ لم يأتِ.
"""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from retail.models import Product
from tax.services import create_wht_settlement, pay_wht_settlement
from tax.tests import make_company
from treasury.models import TreasuryAccount


class WhtPaymentDateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today().replace(day=1) - datetime.timedelta(days=1)
        create_fiscal_year(self.company, self.today.year)
        self.month_start = self.today.replace(day=1)
        self.month_end = self.today.replace(day=calendar.monthrange(self.today.year, self.today.month)[1])
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="WHT-D1",
            purchase_price=Decimal("1000"),
            sale_price=Decimal("1500"),
            cost_method="FIFO",
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        supplier = create_supplier_with_opening(company=self.company, name="مورّد أ", opening_balance=0)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number="PI-WHT-D1",
            invoice_date=self.today,
            wht_rate=Decimal("3"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        self.settlement = create_wht_settlement(self.company, self.month_start, self.month_end, user=self.user)

    def _pay(self, day):
        return pay_wht_settlement(
            self.settlement,
            amount=Decimal("30"),
            treasury_account=self.cash,
            payment_date=day,
            user=self.user,
            confirm_negative_treasury=True,
        )

    def test_future_payment_date_refused(self):
        with self.assertRaisesMessage(ValueError, "المستقبل"):
            self._pay(datetime.date.today() + datetime.timedelta(days=180))

    def test_payment_before_period_end_refused(self):
        with self.assertRaisesMessage(ValueError, "نهاية فترة الخصم"):
            self._pay(self.month_start)

    def test_payment_after_period_end_accepted(self):
        paid = self._pay(self.month_end)
        self.assertGreater(paid.paid_amount, Decimal("0"))
