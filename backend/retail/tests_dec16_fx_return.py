"""مرتجع فاتورة بيع بعملة أجنبية — بند ١/١٣ من تقرير ١٦/١٢/٢٠٢٦.

كان المرتجع يُرفض برسالة «غير مدعوم — سجّل المرتجع كقيد يدوي»، والقيد
اليدوي لا يخفض متبقي الفاتورة في الذمة الفرعية ولا يرد نصيب إعادة
التقييم، فتنفصل ذمة العميل عن رصيد 1100.

الآن: بنود المرتجع بعملة الفاتورة، وإجمالياته بالأساسي بسعر صرفها،
وذمة العميل تُخفَّض بقيمتها الدفترية (الأصلية + نصيبها من إعادة
التقييم)، والفرق فرق عملة: الجزء الناتج عن إعادة تقييم سابقة يُعكس من
غير المحقق (4720/5720)، والباقي فرق محقق (4710/5710).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from currency.services import revalue_open_invoices
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine
from retail.services import customer_outstanding, post_sales_invoice, post_sales_return
from retail.tests import make_company
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def gl(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in lines), Decimal("0"))


class ForeignSalesReturnTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.day1 = datetime.date(2026, 3, 1)
        self.day2 = datetime.date(2026, 3, 20)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day1, rate=Decimal("50"))
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day2, rate=Decimal("55"))
        self.customer = create_customer_with_opening(company=self.company, name="عميل أجنبي", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="خدمة أجنبية",
            sku="SVC-FXR",
            purchase_price=Decimal("0"),
            sale_price=Decimal("50"),
            cost_method="FIFO",
            is_service=True,
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=self.day1,
            description="تمويل الصندوق",
        )

    def _invoice(self, *, units="2", unit_price="50", number="SI-FXR-1", payment_method=None):
        cash = payment_method == SalesInvoice.PaymentMethod.CASH
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.day1,
            payment_method=payment_method or SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            currency=self.usd,
            exchange_rate=Decimal("50"),
            treasury_account=self.cash if cash else None,
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(units),
            unit_price=Decimal(unit_price),
            tax_rate=Decimal("0"),
        )
        return post_sales_invoice(invoice, created_by=self.user), line

    def _return(self, invoice, line, *, qty, price, date=None, treasury=None):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            treasury_account=treasury,
            return_date=date or self.day2,
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.product,
            invoice_line=line,
            quantity=Decimal(qty),
            unit_price=Decimal(price),
            tax_rate=Decimal("0"),
        )
        return ret

    def _assert_entry_balanced(self, entry):
        debits = sum((line.debit for line in entry.lines.all()), Decimal("0"))
        credits = sum((line.credit for line in entry.lines.all()), Decimal("0"))
        self.assertEqual(debits, credits, "القيد غير متوازن")

    def test_full_return_after_revaluation_clears_receivable_and_reverses_unrealized_fx(self):
        """السيناريو المنفّذ في التقرير: 100$ بسعر 50 ثم إعادة تقييم 55 ثم مرتجع كامل."""
        invoice, line = self._invoice()
        self.assertEqual(gl(self.company, "1100"), Decimal("5000.00"))
        self.assertEqual(gl(self.company, "4000"), Decimal("-5000.00"))

        revalue_open_invoices(self.company, self.usd, self.day2, user=self.user)
        self.assertEqual(gl(self.company, "1100"), Decimal("5500.00"))
        self.assertEqual(gl(self.company, "4720"), Decimal("-500.00"))

        ret = self._return(invoice, line, qty="2", price="50")
        post_sales_return(ret, created_by=self.user, branch=self.branch)
        ret.refresh_from_db()

        self.assertEqual(ret.status, SalesReturn.Status.POSTED)
        self._assert_entry_balanced(ret.journal_entry)
        # الإيراد عُكس بالكامل بسعر الفاتورة، والذمة أُقفلت بقيمتها الدفترية.
        self.assertEqual(gl(self.company, "1100"), Decimal("0.00"))
        self.assertEqual(gl(self.company, "4000"), Decimal("0.00"))
        # نصيب إعادة التقييم عاد من حساب غير المحقق، فلا رصيد معلّق.
        self.assertEqual(gl(self.company, "4720"), Decimal("0.00"))
        self.assertEqual(gl(self.company, "4710"), Decimal("0.00"))
        self.assertEqual(gl(self.company, "5710"), Decimal("0.00"))
        # الذمة الفرعية تطابق الدفتر.
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("0.00"))

    def test_partial_return_reduces_receivable_by_its_carrying_share(self):
        """مرتجع نصف الكمية بعد إعادة التقييم: نصيبه من الأصل ومن الفرق."""
        invoice, line = self._invoice()
        revalue_open_invoices(self.company, self.usd, self.day2, user=self.user)
        self.assertEqual(gl(self.company, "1100"), Decimal("5500.00"))

        ret = self._return(invoice, line, qty="1", price="50")
        post_sales_return(ret, created_by=self.user, branch=self.branch)

        self._assert_entry_balanced(ret.journal_entry)
        self.assertEqual(gl(self.company, "1100"), Decimal("2750.00"))
        self.assertEqual(gl(self.company, "4000"), Decimal("-2500.00"))
        self.assertEqual(gl(self.company, "4720"), Decimal("-250.00"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("2750.00"))

    def test_cash_refund_after_rate_change_books_realized_loss(self):
        """فاتورة نقدية: الرد بسعر يوم المرتجع، والفرق خسارة عملة محققة."""
        invoice, line = self._invoice(payment_method=SalesInvoice.PaymentMethod.CASH)
        self.assertEqual(gl(self.company, "1000"), Decimal("105000.00"))

        ret = self._return(invoice, line, qty="2", price="50", treasury=self.cash)
        post_sales_return(ret, created_by=self.user, branch=self.branch)
        ret.refresh_from_db()

        self._assert_entry_balanced(ret.journal_entry)
        # 100$ بسعر 55 = 5,500 خرجت من الصندوق، والمقابل المُسجّل 5,000.
        self.assertEqual(gl(self.company, "5710"), Decimal("500.00"))
        self.assertEqual(gl(self.company, "4710"), Decimal("0.00"))
        self.assertEqual(gl(self.company, "4000"), Decimal("0.00"))
        self.assertEqual(gl(self.company, "1000"), Decimal("99500.00"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("99500.00"))
