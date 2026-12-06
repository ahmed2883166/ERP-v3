"""مطابقة كشف حساب الشريك مع الدليل عند تسوية فواتير أجنبية بسعر مختلف."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from currency.tests import make_company
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import create_supplier_payment, post_purchase_invoice
from reports.services import partner_statement
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import create_customer_receipt, post_sales_invoice
from treasury.models import TreasuryAccount


def gl(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in lines), Decimal("0"))


class FxPartnerStatementTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.today = datetime.date.today()
        self.settle_day = self.today + datetime.timedelta(days=1)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.today, rate=Decimal("40"))
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=self.settle_day, rate=Decimal("43")
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.service = Product.objects.create(
            company=self.company,
            name="خدمة",
            sku="SVC-FX",
            purchase_price=Decimal("0"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            is_service=True,
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="FX-1",
            purchase_price=Decimal("200"),
            sale_price=Decimal("300"),
            cost_method="FIFO",
        )

    def _sales_invoice(self, number, amount_fc):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.service,
            quantity=Decimal("1"),
            unit_price=Decimal(amount_fc),
            tax_rate=Decimal("0"),
        )
        return post_sales_invoice(invoice, created_by=self.user)

    def _statement(self, kind, partner, date_to):
        return partner_statement(self.company, kind, partner, self.today, date_to)

    def test_foreign_customer_settled_at_different_rate(self):
        invoice = self._sales_invoice("S-FX-1", "100")
        before = self._statement("customer", self.customer, self.today)
        self.assertEqual(before["closing_balance"], "4000.00")
        self.assertEqual(gl(self.company, "1100"), Decimal("4000"))
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("4300"),
            receipt_date=self.settle_day,
            allocations=[{"invoice": invoice.pk, "amount": "4300", "amount_fc": "100"}],
            created_by=self.user,
        )
        after = self._statement("customer", self.customer, self.settle_day)
        self.assertEqual(after["closing_balance"], "0.00")
        self.assertEqual(gl(self.company, "1100"), Decimal("0"))
        self.assertEqual(gl(self.company, "4710"), Decimal("-300"))

    def test_foreign_customer_partial_and_multi_invoice_one_receipt(self):
        first = self._sales_invoice("S-FX-A", "100")
        second = self._sales_invoice("S-FX-B", "50")
        # تحصيل جزئي من الأولى: 50$ بسعر 43.
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("2150"),
            receipt_date=self.settle_day,
            allocations=[{"invoice": first.pk, "amount": "2150", "amount_fc": "50"}],
            created_by=self.user,
        )
        mid = self._statement("customer", self.customer, self.settle_day)
        self.assertEqual(Decimal(mid["closing_balance"]), gl(self.company, "1100"))
        self.assertEqual(mid["closing_balance"], "4000.00")
        # إيصال واحد يخصص باقي الأولى وكل الثانية.
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("4300"),
            receipt_date=self.settle_day,
            allocations=[
                {"invoice": first.pk, "amount": "2150", "amount_fc": "50"},
                {"invoice": second.pk, "amount": "2150", "amount_fc": "50"},
            ],
            created_by=self.user,
        )
        after = self._statement("customer", self.customer, self.settle_day)
        self.assertEqual(after["closing_balance"], "0.00")
        self.assertEqual(gl(self.company, "1100"), Decimal("0"))
        self.assertEqual(gl(self.company, "4710"), Decimal("-450"))

    def test_foreign_supplier_settled_at_different_rate_partial(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-FX-1",
            invoice_date=self.today,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("200"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        before = self._statement("supplier", self.supplier, self.today)
        self.assertEqual(before["closing_balance"], "8000.00")
        self.assertEqual(gl(self.company, "2000"), Decimal("-8000"))
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.settle_day,
            amount=Decimal("4300"),
            allocations=[{"invoice": invoice.pk, "amount": "4300", "amount_fc": "100"}],
            user=self.user,
            confirm_negative_treasury=True,
        )
        after = self._statement("supplier", self.supplier, self.settle_day)
        self.assertEqual(after["closing_balance"], "4000.00")
        self.assertEqual(gl(self.company, "2000"), Decimal("-4000"))
        self.assertEqual(gl(self.company, "5710"), Decimal("300"))


class FxSupplierCarryingTests(FxPartnerStatementTests):
    def test_revalued_supplier_remaining_equals_gl_before_and_after_settlement(self):
        """فاتورة 50,000 أُعيد تقييمها إلى 55,000 ثم سُددت نقدًا 56,000:
        المستحق قبل السداد 55,000 = رصيد 2000، وبعدها صفر، والفرق 1,000 خسارة 5710."""
        from currency.services import revalue_open_invoices
        from purchasing.services import purchase_invoice_payment_map, supplier_outstanding

        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-FX-CARRY",
            invoice_date=self.today,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("125"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        self.assertEqual(gl(self.company, "2000"), Decimal("-50000"))
        ExchangeRate.objects.filter(company=self.company, currency=self.usd, rate_date=self.settle_day).update(
            rate=Decimal("44")
        )
        revalue_open_invoices(self.company, self.usd, self.settle_day, user=self.user)
        self.assertEqual(gl(self.company, "2000"), Decimal("-55000"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("55000.00"))
        self.assertEqual(
            purchase_invoice_payment_map(self.company, [invoice])[invoice.pk]["remaining_amount"],
            Decimal("55000.00"),
        )
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=self.settle_day,
            amount=Decimal("56000"),
            allocations=[{"invoice": invoice.pk, "amount": "56000", "amount_fc": "1250"}],
            user=self.user,
            confirm_negative_treasury=True,
        )
        self.assertEqual(gl(self.company, "2000"), Decimal("0"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))
        # 5710 = خسارة إعادة التقييم 5,000 + الخسارة المحققة عند السداد 1,000.
        self.assertEqual(gl(self.company, "5710"), Decimal("6000"))
