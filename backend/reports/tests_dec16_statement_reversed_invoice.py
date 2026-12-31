"""بند ٦ (تقرير ١٦ ديسمبر): كشف الشريك التاريخي يستبعد الفاتورة المعكوسة كليًا.

الفاتورة كانت فعّالة من تاريخها حتى تاريخ العكس، فكشف الشهر الذي صدرت
فيه يجب أن يظل يعرضها برصيدها كما في ٣١ من الشهر — كالميزان في ذلك
التاريخ — وأن يظهر أثر العكس في شهر العكس لا أن تُحذف الفاتورة من
الكل. قبل الإصلاح كان الكشف يُفلتر على «المرحّلة فقط» فتصير فاتورة
يناير صفرًا بلا أي سطر بعد عكسها في فبراير.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from accounting.services import get_account
from core.services import create_fiscal_year
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice
from purchasing.services import post_purchase_invoice, reverse_purchase_invoice
from reports.services import partner_statement
from retail.models import SalesInvoice
from retail.services import post_sales_invoice, reverse_sales_invoice
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

from .tests import make_company

JAN_1 = datetime.date(2026, 1, 1)
JAN_31 = datetime.date(2026, 1, 31)
DEC_1 = datetime.date(2026, 12, 1)
DEC_31 = datetime.date(2026, 12, 31)


# الساعة مثبتة على آخر ٢٠٢٦: التست بيقارن كشف ديسمبر ٢٠٢٦ بعد عكس فاتورة
# يناير. يوم أول يناير ٢٠٢٧ يقع العكس في يناير ٢٠٢٧ فلا يظهر في كشف ديسمبر،
# والتست يفشل بسبب يوم التشغيل لا بسبب سلوك الكشف.
@override_settings(TEST_TODAY=datetime.date(2026, 12, 31))
class ReversedInvoiceInHistoricalStatementTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.customer = create_customer_with_opening(company=self.company, name="عميل كشف", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد كشف", opening_balance=0)
        from retail.models import Product

        self.product = Product.objects.create(
            company=self.company,
            name="صنف كشف",
            sku="ST-REV-1",
            purchase_price=Decimal("600"),
            sale_price=Decimal("1000"),
            is_service=True,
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
            transaction_date=JAN_1,
            description="تمويل الصندوق",
            created_by=self.user,
        )

    def _sales_invoice(self, day=datetime.date(2026, 1, 15), total="1000"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=day,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        invoice.lines.create(
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal(total),
            tax_rate=Decimal("0"),
        )
        return invoice

    def test_january_statement_keeps_fully_reversed_invoice(self):
        invoice = post_sales_invoice(self._sales_invoice(), created_by=self.user)
        before = partner_statement(self.company, "customer", self.customer, JAN_1, JAN_31)
        self.assertEqual(Decimal(before["closing_balance"]), Decimal("1000.00"))

        # العكس بتاريخ لاحق (اليوم) — كشف يناير نفسه لا يتغير.
        reverse_sales_invoice(SalesInvoice.objects.get(pk=invoice.pk), created_by=self.user, reason="اختبار")

        after = partner_statement(self.company, "customer", self.customer, JAN_1, JAN_31)
        self.assertEqual(
            Decimal(after["closing_balance"]),
            Decimal("1000.00"),
            "كشف يناير يجب أن يطابق ميزان ٣١ يناير رغم العكس اللاحق",
        )
        self.assertTrue(
            any(
                line.get("reference") == invoice.number or line.get("number") == invoice.number
                for line in after["lines"]
            ),
            f"الفاتورة غابت من كشف يناير: {after['lines']}",
        )
        # العكس يظهر في شهره هو.
        december = partner_statement(self.company, "customer", self.customer, DEC_1, DEC_31)
        self.assertEqual(Decimal(december["closing_balance"]), Decimal("0.00"))

    def test_supplier_statement_keeps_fully_reversed_invoice(self):
        from retail.models import Product

        stock_product = Product.objects.create(
            company=self.company,
            name="صنف مشترى",
            sku="ST-REV-2",
            purchase_price=Decimal("500"),
            sale_price=Decimal("700"),
        )
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=datetime.date(2026, 1, 20),
        )
        invoice.lines.create(
            product=stock_product,
            quantity=Decimal("1"),
            unit_cost=Decimal("500"),
            tax_rate=Decimal("0"),
        )
        invoice = post_purchase_invoice(invoice, user=self.user)
        before = partner_statement(self.company, "supplier", self.supplier, JAN_1, JAN_31)
        self.assertEqual(Decimal(before["closing_balance"]), Decimal("500.00"))

        reverse_purchase_invoice(PurchaseInvoice.objects.get(pk=invoice.pk), user=self.user)

        after = partner_statement(self.company, "supplier", self.supplier, JAN_1, JAN_31)
        self.assertEqual(Decimal(after["closing_balance"]), Decimal("500.00"))
        december = partner_statement(self.company, "supplier", self.supplier, DEC_1, DEC_31)
        self.assertEqual(Decimal(december["closing_balance"]), Decimal("0.00"))
