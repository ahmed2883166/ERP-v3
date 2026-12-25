"""بند ٣٢: الأعمار والمستحق وكشف العميل يقولون نفس الرقم بعد شيك مؤجل مستلَم."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import accounting_settings, get_account
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.services import create_customer_with_opening
from reports.services import ar_aging, partner_statement
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import customer_outstanding, post_sales_invoice
from treasury.models import TreasuryAccount

from cheques.models import Cheque
from cheques.services import bounce_cheque, create_cheque


class PostDatedStatementParityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        create_fiscal_year(cls.company, cls.today.year + 1)
        cls.company.post_dated_cheques_enabled = True
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك كشف ٣٢",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل كشف ٣٢", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف كشف ٣٢",
            sku="P-B32S",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("500"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="b32s",
        )
        settings_row = accounting_settings(cls.company)
        settings_row.notes_receivable_account = get_account(cls.company, "1120")
        settings_row.save(update_fields=["notes_receivable_account"])

    def _invoice(self, number="SI-B32S", amount=Decimal("10000")):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today - datetime.timedelta(days=20),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=amount / Decimal("100"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def _cheque(self, invoice, number="CH-B32S"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("10000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=30),
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            allocations=[{"invoice": invoice.pk, "amount": "10000"}],
        )

    def _three_numbers(self):
        aging = Decimal(str(ar_aging(self.company, self.today)["total"]))
        outstanding = Decimal(str(customer_outstanding(self.company, self.customer)))
        statement = Decimal(
            str(
                partner_statement(
                    self.company,
                    "customer",
                    self.customer,
                    self.today - datetime.timedelta(days=90),
                    self.today,
                )["closing_balance"]
            )
        )
        return aging, outstanding, statement

    def test_three_reports_agree_after_receiving_a_post_dated_cheque(self):
        invoice = self._invoice()
        aging, outstanding, statement = self._three_numbers()
        self.assertEqual((aging, outstanding, statement), (Decimal("10000.00"),) * 3)

        self._cheque(invoice)
        aging, outstanding, statement = self._three_numbers()
        # التلاتة نفس الرقم: صفر — مش كل واحد لوحده.
        self.assertEqual((aging, outstanding, statement), (Decimal("0.00"),) * 3)

    def test_three_reports_agree_after_the_cheque_bounces(self):
        invoice = self._invoice("SI-B32S-B")
        cheque = self._cheque(invoice, "CH-B32S-B")
        self.assertEqual(self._three_numbers(), (Decimal("0.00"),) * 3)

        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        aging, outstanding, statement = self._three_numbers()
        self.assertEqual((aging, outstanding, statement), (Decimal("10000.00"),) * 3)
