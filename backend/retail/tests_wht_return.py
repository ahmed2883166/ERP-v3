"""BUG-018: مرتجع مبيعات بخصم منبع يعكس 1140 ويرد الصافي فقط."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import NegativeTreasuryConfirmationRequired, effective_journal_lines, get_account, post_journal
from partners.services import create_customer_with_opening
from purchasing.tests import make_company
from reports.services import ar_aging, partner_statement
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine
from retail.services import (
    customer_outstanding,
    invoice_remaining_for_allocation,
    post_sales_invoice,
    post_sales_return,
    sales_invoice_payment_map,
)
from treasury.models import TreasuryAccount


class SalesReturnWhtTests(TestCase):
    def test_return_reverses_wht_receivable(self):
        company, branch, user = make_company()
        customer = create_customer_with_opening(company=company, name="عميل", opening_balance=0)
        product = Product.objects.create(
            company=company,
            name="خدمة",
            sku="SVC-WHT",
            purchase_price=Decimal("0"),
            sale_price=Decimal("1000"),
            cost_method="FIFO",
            is_service=True,
        )
        invoice = SalesInvoice.objects.create(
            company=company,
            branch=branch,
            customer=customer,
            number="INV-WHT",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            wht_rate=Decimal("3"),
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice, product=product, quantity=Decimal("1"), unit_price=Decimal("1000"), tax_rate=Decimal("0")
        )
        post_sales_invoice(invoice, created_by=user)
        sales_return = SalesReturn.objects.create(
            company=company,
            branch=branch,
            customer=customer,
            sales_invoice=invoice,
            number="SR-WHT",
            return_date=datetime.date.today(),
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            product=product,
            invoice_line=line,
            quantity=Decimal("1"),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(sales_return, created_by=user)

        def gl(code):
            lines = effective_journal_lines(company).filter(account__code=code)
            return sum((row.debit - row.credit for row in lines), Decimal("0"))

        # العميل وخصم المنبع والإيراد كلها صفر بعد المرتجع الكامل.
        self.assertEqual(gl("1100"), Decimal("0"))
        self.assertEqual(gl("1140"), Decimal("0"))
        self.assertEqual(gl("4000"), Decimal("0"))

    def _invoice_and_return(self, *, quantity, return_quantity, wht_rate="0", treasury_account=None):
        company, branch, user = make_company()
        customer = create_customer_with_opening(company=company, name="عميل", opening_balance=0)
        product = Product.objects.create(
            company=company,
            name="خدمة",
            sku="SVC-WHT-2",
            purchase_price=Decimal("0"),
            sale_price=Decimal("1000"),
            cost_method="FIFO",
            is_service=True,
        )
        invoice = SalesInvoice.objects.create(
            company=company,
            branch=branch,
            customer=customer,
            number="INV-WHT-2",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            wht_rate=Decimal(wht_rate),
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal(quantity),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=user)
        sales_return = SalesReturn.objects.create(
            company=company,
            branch=branch,
            customer=customer,
            sales_invoice=invoice,
            number="SR-WHT-2",
            return_date=datetime.date.today(),
            treasury_account=treasury_account(company) if treasury_account else None,
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            product=product,
            invoice_line=line,
            quantity=Decimal(return_quantity),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(sales_return, created_by=user)
        return company, customer, invoice

    def _assert_all_views(self, company, customer, invoice, expected):
        today = datetime.date.today()
        gl_1100 = sum(
            (row.debit - row.credit for row in effective_journal_lines(company).filter(account__code="1100")),
            Decimal("0"),
        )
        self.assertEqual(gl_1100, expected)
        self.assertEqual(customer_outstanding(company, customer), expected)
        self.assertEqual(Decimal(ar_aging(company, today)["net_total"]), expected)
        statement = partner_statement(company, "customer", customer, today, today)
        self.assertEqual(Decimal(statement["closing_balance"]), expected)
        payment = sales_invoice_payment_map(company, [invoice])[invoice.pk]
        self.assertEqual(payment["remaining_amount"], expected)
        self.assertEqual(payment["excess_amount"], Decimal("0"))
        self.assertEqual(invoice_remaining_for_allocation(company, invoice), expected)

    def test_partial_wht_return_aging_outstanding_statement_gl_agree(self):
        # فاتورة 1000 بخصم منبع 3% (ذمة 970) ومرتجع جزئي 500
        # (خصم منبع مرتجع 15، دائن 1100 بصافي 485) → المتبقي 485
        # في كل العروض، لا 470 بخصم إجمالي المرتجع.
        company, customer, invoice = self._invoice_and_return(quantity="1", return_quantity="0.5", wht_rate="3")
        self._assert_all_views(company, customer, invoice, Decimal("485.00"))

    def test_cash_return_on_uncollected_credit_invoice_needs_confirmation(self):
        # قرار المالك: لا سقف صامت. فاتورة آجلة 10000 **لم تُحصّل** ومرتجع
        # نقدي 4000 = بوابة تأكيد صريحة (409) تسمّي المبلغ والنتيجة، وصاحب
        # الصلاحية يقرر. بعد التأكيد الصريح يخرج النقد فعلًا (1000 ينزل
        # 4000) و1100 ينزل إلى 6000 في الأستاذ والكشف والأعمار وحالة السداد.
        def cash(company):
            account = TreasuryAccount.objects.create(
                company=company,
                name="الصندوق",
                kind=TreasuryAccount.Kind.CASH,
                account=get_account(company, "1000"),
                current_balance=Decimal("10000"),
            )
            post_journal(
                company=company,
                entry_date=datetime.date.today(),
                description="رصيد نقدية افتتاحي",
                lines=[
                    {"account": get_account(company, "1000"), "debit": Decimal("10000")},
                    {"account": get_account(company, "3100"), "credit": Decimal("10000")},
                ],
            )
            return account

        with self.assertRaises(NegativeTreasuryConfirmationRequired):
            company, customer, invoice = self._invoice_and_return(
                quantity="10", return_quantity="4", treasury_account=cash
            )
        sales_return = SalesReturn.objects.get(number="SR-WHT-2")
        self.assertEqual(sales_return.status, SalesReturn.Status.DRAFT)
        # البديل الصحيح الذي يفرضه الرفض: مرتجع غير نقدي — يخفّض 1100 إلى
        # 6000 ولا يخرج نقدًا من الدرج (لا رد نقدي على فاتورة لم تُحصّل).
        sales_return.treasury_account = None
        sales_return.save(update_fields=["treasury_account"])
        post_sales_return(sales_return, created_by=None)
        company, customer, invoice = sales_return.company, sales_return.customer, sales_return.sales_invoice
        self._assert_all_views(company, customer, invoice, Decimal("6000.00"))
        sales_return.refresh_from_db()
        self.assertIsNone(sales_return.refund_cash_amount)
        self.assertIsNone(sales_return.treasury_account)
