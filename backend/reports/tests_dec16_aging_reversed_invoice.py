"""أعمار الذمم كما في تاريخ: الفاتورة المعكوسة تبقى دينًا حتى تاريخ عكسها.

كان ar_aging/ap_aging يفلتران «المرحّلة فقط»، ففاتورة يناير بعد عكسها
في مارس تختفي من أعمار ٣١ يناير نفسها، فيخالف التقرير رصيد 1100/2000
في الأستاذ لنفس التاريخ. الإصلاح: تمرير تواريخ العكس في اختيار
الفواتير (نفس نمط كشف الشريك)، والفاتورة تبقى حتى تاريخ العكس.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice
from purchasing.services import post_purchase_invoice, reverse_purchase_invoice
from reports.services import ap_aging, ar_aging
from retail.models import Product, SalesInvoice
from retail.services import post_sales_invoice, reverse_sales_invoice
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

from .tests import make_company

JAN_15 = datetime.date(2026, 1, 15)
JAN_31 = datetime.date(2026, 1, 31)
DEC_31 = datetime.date(2026, 12, 31)


class ReversedInvoiceAgingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.customer = create_customer_with_opening(company=self.company, name="عميل أعمار", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد أعمار", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أعمار",
            sku="AGE-REV-1",
            purchase_price=Decimal("600"),
            sale_price=Decimal("1000"),
            is_service=True,
        )
        self.stock_product = Product.objects.create(
            company=self.company,
            name="صنف أعمار مخزون",
            sku="AGE-REV-2",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        from treasury.models import TreasuryTransaction

        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل الصندوق",
            created_by=self.user,
        )

    def _sales_invoice(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=JAN_15,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("1"), unit_price=Decimal("1000"), tax_rate=Decimal("0")
        )
        return post_sales_invoice(invoice, created_by=self.user)

    def test_ar_aging_keeps_invoice_until_its_reversal_date(self):
        invoice = self._sales_invoice()
        self.assertEqual(Decimal(ar_aging(self.company, JAN_31)["total"]), Decimal("1000.00"))
        reverse_sales_invoice(SalesInvoice.objects.get(pk=invoice.pk), created_by=self.user, reason="اختبار")
        # يناير كما في ٣١ يناير: الدين كان قائمًا — يطابق 1100 في ذلك التاريخ.
        self.assertEqual(Decimal(ar_aging(self.company, JAN_31)["total"]), Decimal("1000.00"))
        # وبعد تاريخ العكس لا يبقى.
        self.assertEqual(Decimal(ar_aging(self.company, DEC_31)["total"]), Decimal("0.00"))

    def test_ap_aging_keeps_invoice_until_its_reversal_date(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=JAN_15,
        )
        invoice.lines.create(
            product=self.stock_product, quantity=Decimal("1"), unit_cost=Decimal("500"), tax_rate=Decimal("0")
        )
        invoice = post_purchase_invoice(invoice, user=self.user)
        self.assertEqual(Decimal(ap_aging(self.company, JAN_31)["total"]), Decimal("500.00"))
        reverse_purchase_invoice(PurchaseInvoice.objects.get(pk=invoice.pk), user=self.user)
        self.assertEqual(Decimal(ap_aging(self.company, JAN_31)["total"]), Decimal("500.00"))
        self.assertEqual(Decimal(ap_aging(self.company, DEC_31)["total"]), Decimal("0.00"))
