"""بندا ٨ و١٠ من تقرير الضرائب: تسوية خصم المنبع.

٨ — مفتاح الفترة (YYYY-MM) كان يحرس شهر البداية وحده، فمستند ١٥ يناير —
١٤ فبراير يمرّ بجانب مستند ١–٣١ يناير ويُسوّي الخصم نفسه مرتين.
١٠ — سداد المستند كان يقبل تاريخًا مستقبلًا أو تاريخًا قبل نهاية الفترة.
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


class WhtSettlementOpenItemsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today().replace(day=1) - datetime.timedelta(days=1)
        create_fiscal_year(self.company, self.today.year)
        self.month_start = self.today.replace(day=1)
        self.month_end = self.today.replace(day=calendar.monthrange(self.today.year, self.today.month)[1])
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="WHT-20",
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
        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number="PI-WHT-20",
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

    def test_overlapping_period_is_rejected(self):
        overlapping_start = self.month_start + datetime.timedelta(days=14)
        overlapping_end = self.month_end + datetime.timedelta(days=14)
        with self.assertRaisesMessage(ValueError, "تتداخل مع مستند قائم"):
            create_wht_settlement(self.company, overlapping_start, overlapping_end, user=self.user)

    def test_same_period_is_still_rejected(self):
        with self.assertRaisesMessage(ValueError, "تتداخل مع مستند قائم"):
            create_wht_settlement(self.company, self.month_start, self.month_end, user=self.user)

    def test_future_payment_date_is_rejected(self):
        tomorrow = datetime.date.today() + datetime.timedelta(days=1)
        with self.assertRaisesMessage(ValueError, "مستقبلي"):
            pay_wht_settlement(
                self.settlement,
                amount=Decimal("30"),
                treasury_account=self.cash,
                payment_date=tomorrow,
                user=self.user,
            )

    def test_payment_date_before_period_end_is_rejected(self):
        with self.assertRaisesMessage(ValueError, "قبل نهاية فترة المستند"):
            pay_wht_settlement(
                self.settlement,
                amount=Decimal("30"),
                treasury_account=self.cash,
                payment_date=self.month_start,
                user=self.user,
            )

    def test_payment_on_period_end_is_accepted(self):
        paid = pay_wht_settlement(
            self.settlement,
            amount=Decimal("30"),
            treasury_account=self.cash,
            payment_date=self.month_end,
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.assertEqual(paid.paid_amount, Decimal("30.00"))
