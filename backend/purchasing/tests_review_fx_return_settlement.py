"""مراجعة 2026-12-13 — القسم الأول، البند 3:
سداد فاتورة شراء أجنبية بعد مرتجع وإعادة تقييم.

السيناريو المذكور في التقرير: شراء 100$ بسعر 40، مرتجع 40$، إعادة تقييم
بسعر 50، ثم سداد 60$ بسعر 50. المطلوب: رصيد 2000 ينتهي صفرًا، والخسارة
المحققة 600 بالضبط، بلا ربح وهمي ولا رصيد مقلوب — أي أن فرق العملة عند
السداد لا يحسب نصيب المرتجع مرتين.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from currency.services import revalue_open_invoices
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseReturn, PurchaseReturnLine
from purchasing.services import (
    create_supplier_payment,
    post_purchase_invoice,
    post_purchase_return,
    supplier_outstanding,
)
from purchasing.tests import make_company
from retail.models import Product
from treasury.models import TreasuryAccount


class ForeignPurchaseReturnSettlementTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.usd = get_or_create_currency("USD")
        self.today = datetime.date.today()
        self.day1 = self.today - datetime.timedelta(days=4)
        self.day2 = self.today - datetime.timedelta(days=3)
        self.day3 = self.today - datetime.timedelta(days=2)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="FX-R",
            purchase_price=Decimal("40"),
            sale_price=Decimal("60"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day1, rate=Decimal("40"))

    def _gl(self, code):
        lines = effective_journal_lines(self.company).filter(account=get_account(self.company, code))
        return sum((line.debit - line.credit for line in lines), Decimal("0")).quantize(Decimal("0.01"))

    def test_pay_after_return_and_revaluation_clears_payable(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=self.day1,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        # المستحق بالأساسي 4,000 (= 100$ × 40).
        self.assertEqual(self._gl("2000"), Decimal("-4000.00"))

        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            return_date=self.day2,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            invoice_line=invoice.lines.get(),
            quantity=Decimal("40"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pr, user=self.user)
        # المرتجع 40$ بسعر الفاتورة 40 = 1,600 مدين 2000.
        self.assertEqual(self._gl("2000"), Decimal("-2400.00"))

        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day3, rate=Decimal("50"))
        revalue_open_invoices(self.company, self.usd, self.day3, user=self.user)
        # المتبقي 60$ × 50 = 3,000 → خسارة غير محققة 600.
        self.assertEqual(self._gl("2000"), Decimal("-3000.00"))

        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=Decimal("3000"),
            user=self.user,
            allocations=[{"invoice": invoice.pk, "amount": "3000"}],
            confirm_negative_treasury=True,
        )
        # الذمة صفر، والخسارة المحققة 600 (لا ربح وهمي ولا رصيد مقلوب).
        self.assertEqual(self._gl("2000"), Decimal("0.00"))
        self.assertEqual(self._gl("5710"), Decimal("600.00"))
        self.assertEqual(self._gl("4710"), Decimal("0.00"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))

    def test_unallocated_payment_after_return_and_revaluation(self):
        """سداد على مستوى المورّد بلا تخصيص (المسار اليومي): الذمة تُقفل،
        والمستحق الفرعي يطابق 2000، وفرق العملة لا يُحتسب مرتين."""
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=self.day1,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            return_date=self.day2,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=self.product,
            invoice_line=invoice.lines.get(),
            quantity=Decimal("40"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pr, user=self.user)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day3, rate=Decimal("50"))
        revalue_open_invoices(self.company, self.usd, self.day3, user=self.user)

        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=Decimal("3000"),
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.assertEqual(self._gl("2000"), Decimal("0.00"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))
