"""fixes30 G2: عكس مرتجع AVG بعد حركات لاحقة غيّرت المتوسط.

مرتجع وحدة بتكلفة أصلية 50، ثم استلام لاحق رفع المتوسط إلى
76.32. عكس المرتجع كان يخصم بالمتوسط الحالي (76.32) بينما عكس
القيد ينقص 1200 بـ 50 فقط، فيظهر فرق 26.32 بين المخزون والأستاذ.
الصح: الخصم بقيمة المرتجع الأصلية وإعادة حساب المتوسط.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.models import JournalLine
from accounting.services import get_account, post_journal
from partners.services import create_customer_with_opening
from retail.costing import receive_stock, stock_value
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine, Stock
from retail.services import post_sales_invoice, post_sales_return, reverse_sales_return
from retail.tests import make_company


class ReverseReturnAvgCostTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف متوسط",
            sku="AVG-REV",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        cls.today = datetime.date.today()

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.customer.refresh_from_db()
        self.product.refresh_from_db()

    def _gl_1200(self):
        return JournalLine.objects.filter(
            entry__company=self.company, account=get_account(self.company, "1200")
        ).aggregate(net=Sum("debit") - Sum("credit"))["net"] or Decimal("0")

    def _receive_with_journal(self, quantity, unit_cost):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            source_type="test",
            source_id=f"recv-{quantity}-{unit_cost}",
        )
        value = Decimal(quantity) * Decimal(unit_cost)
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="استلام مخزون",
            lines=[
                {"account": get_account(self.company, "1200"), "debit": value, "credit": Decimal("0")},
                {"account": get_account(self.company, "2000"), "debit": Decimal("0"), "credit": value},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def test_reverse_return_after_average_changed_matches_gl(self):
        # 10 @ 50: مخزون وأستاذ 500.
        self._receive_with_journal("10", "50")
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("500.00"))
        self.assertEqual(self._gl_1200(), Decimal("500.00"))

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-AVG",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("450.00"))
        self.assertEqual(self._gl_1200(), Decimal("450.00"))

        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            number="SR-AVG",
            return_date=self.today,
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.product,
            invoice_line=invoice.lines.get(),
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(ret, created_by=self.user)
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("500.00"))
        self.assertEqual(self._gl_1200(), Decimal("500.00"))

        # حركة لاحقة: 10 @ 102.64 ترفع المتوسط إلى 76.32.
        self._receive_with_journal("10", "102.64")
        stock = Stock.objects.get(branch=self.branch, product=self.product)
        self.assertEqual(stock.quantity, Decimal("20"))
        self.assertEqual(stock.average_cost, Decimal("76.3200"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("1526.40"))
        self.assertEqual(self._gl_1200(), Decimal("1526.40"))

        # عكس المرتجع: ينقص المخزون والأستاذ بـ 50 الأصلية لا 76.32.
        reverse_sales_return(ret, created_by=self.user)
        stock.refresh_from_db()
        self.assertEqual(stock.quantity, Decimal("19"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("1476.40"))
        self.assertEqual(self._gl_1200(), Decimal("1476.40"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), self._gl_1200())
