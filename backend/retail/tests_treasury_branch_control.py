"""ضبط حساب الخزينة في مسارات التجزئة النقدية: الحساب النشط وفرعه.

الفاتورة النقدية/البنكية، والرد النقدي في مرتجع البيع، وعكس كل منهما،
تكتب رصيد الخزينة داخل قيد المستند نفسه (لا عبر post_treasury_transaction)،
فهذه الضوابط تُفحص هنا: خزينة فرع آخر مرفوضة بلا أي قيد أو تغيّر في
الرصيد، والحساب غير النشط مرفوض، والمسار السليم يمر ويحدّث الرصيد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import get_account, seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine, Stock
from retail.services import post_sales_invoice, post_sales_return, reverse_sales_return
from treasury.models import TreasuryAccount


class RetailTreasuryBranchControlTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("20"))
        gl = get_account(self.company, "1000")
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق الفرع الأول",
            kind=TreasuryAccount.Kind.CASH,
            account=gl,
            current_balance=Decimal("10000"),
        )
        self.other_cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.other_branch,
            name="صندوق الفرع الثاني",
            kind=TreasuryAccount.Kind.CASH,
            account=gl,
            current_balance=Decimal("10000"),
        )

    def _invoice(self, treasury, number="INV-1", quantity="2"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CASH,
            treasury_account=treasury,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(quantity),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return invoice

    def _balance(self, treasury):
        return TreasuryAccount.objects.get(pk=treasury.pk).current_balance

    def test_cash_invoice_into_another_branch_treasury_is_rejected(self):
        invoice = self._invoice(self.other_cash)
        balance_before = self._balance(self.other_cash)
        with self.assertRaises(ValueError) as ctx:
            post_sales_invoice(invoice, created_by=self.user)
        message = str(ctx.exception)
        self.assertIn(self.other_cash.name, message)
        self.assertIn(self.other_branch.name, message)
        self.assertIn(self.branch.name, message)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.APPROVED)
        self.assertFalse(JournalEntry.objects.filter(company=self.company, source_type="sales_invoice").exists())
        self.assertEqual(self._balance(self.other_cash), balance_before)

    def test_cash_invoice_into_own_branch_treasury_posts(self):
        invoice = self._invoice(self.cash)
        balance_before = self._balance(self.cash)
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)
        self.assertEqual(self._balance(self.cash), balance_before + invoice.total)

    def test_cash_invoice_with_inactive_treasury_is_rejected(self):
        self.cash.is_active = False
        self.cash.save(update_fields=["is_active"])
        invoice = self._invoice(self.cash)
        with self.assertRaises(ValueError) as ctx:
            post_sales_invoice(invoice, created_by=self.user)
        self.assertIn("غير نشط", str(ctx.exception))
        self.assertIn(self.cash.name, str(ctx.exception))

    def _return(self, invoice, treasury, quantity="1"):
        row = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            number=f"SR-{invoice.pk}",
            return_date=datetime.date.today(),
            treasury_account=treasury,
        )
        SalesReturnLine.objects.create(
            sales_return=row,
            product=self.product,
            invoice_line=invoice.lines.get(),
            quantity=Decimal(quantity),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return row

    def test_cash_refund_from_another_branch_treasury_is_rejected(self):
        invoice = self._invoice(self.cash)
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        row = self._return(invoice, self.other_cash)
        balance_before = self._balance(self.other_cash)
        with self.assertRaises(ValueError) as ctx:
            post_sales_return(row, created_by=self.user)
        message = str(ctx.exception)
        self.assertIn(self.other_cash.name, message)
        self.assertIn(self.other_branch.name, message)
        self.assertIn(self.branch.name, message)
        row.refresh_from_db()
        self.assertEqual(row.status, SalesReturn.Status.DRAFT)
        self.assertFalse(JournalEntry.objects.filter(company=self.company, source_type="sales_return").exists())
        self.assertEqual(self._balance(self.other_cash), balance_before)

    def test_cash_refund_from_own_branch_treasury_posts(self):
        invoice = self._invoice(self.cash)
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        row = self._return(invoice, self.cash)
        balance_before = self._balance(self.cash)
        post_sales_return(row, created_by=self.user)
        row.refresh_from_db()
        self.assertEqual(row.status, SalesReturn.Status.POSTED)
        self.assertEqual(self._balance(self.cash), balance_before - row.total)

    def test_reversing_a_return_after_account_moved_to_another_branch_is_rejected(self):
        invoice = self._invoice(self.cash)
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        row = self._return(invoice, self.cash)
        post_sales_return(row, created_by=self.user)
        row.refresh_from_db()
        TreasuryAccount.objects.filter(pk=self.cash.pk).update(branch=self.other_branch)
        with self.assertRaises(ValueError) as ctx:
            reverse_sales_return(row, created_by=self.user)
        message = str(ctx.exception)
        self.assertIn(self.cash.name, message)
        self.assertIn(self.other_branch.name, message)
        self.assertIn(self.branch.name, message)
        row.refresh_from_db()
        self.assertEqual(row.status, SalesReturn.Status.POSTED)
