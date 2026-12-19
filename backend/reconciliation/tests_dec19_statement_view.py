"""كشف حساب الطرف في سيناريو التوزيع الجزئي + دفعة مقدمة.

إيصال ١٠٠ بتوزيع يدوي ٤٠ ودفعة مقدمة ٦٠: الكشف يجب أن يطابق رصيد 1100،
ويعرض الدفعة المقدمة كسطر مستقل بحالتها، وملخصًا يمنع الالتباس.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import create_supplier_payment, post_purchase_invoice
from reconciliation.models import BankReconciliation, StatementLine
from reconciliation.services import statement_line_invoices
from reports.services import partner_statement
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import create_customer_receipt, post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount


class StatementLineInvoiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل كشف", opening_balance=0)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد كشف", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف كشف",
            sku="RECON-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("500"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="recon",
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك الكشف",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )

    def _invoice(self, number, amount):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal(amount),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def _purchase_invoice(self, number, amount):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=self.today,
            status=PurchaseInvoice.Status.DRAFT,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal(amount),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        return invoice

    def test_statement_of_a_partly_allocated_receipt_ties_to_the_ledger(self):
        invoice = self._invoice("S-STMT", "100")
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.bank,
            amount=Decimal("100"),
            allocations=[{"invoice": invoice.pk, "amount": "40"}],
            created_by=self.user,
            manual_allocations=True,
        )
        statement = partner_statement(self.company, "customer", self.customer, self.today, self.today, branch=None)
        lines = statement["lines"]
        # ثلاثة سطور: الفاتورة، الإيصال، ثم إعادة تصنيف الستين دفعة مقدمة.
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0]["debit"], "100.00")
        self.assertEqual(lines[1]["credit"], "100.00")
        self.assertEqual(lines[2]["debit"], "60.00")
        self.assertEqual(lines[2]["doc_type"], "دفعة مقدمة من إيصال تحصيل")
        # الكشف يطابق رصيد 1100 (٦٠ مدين = متبقي الفاتورة).
        self.assertEqual(statement["closing_balance"], "60.00")
        # والدفعة المقدمة تظهر في قسمها المستقل بالالتزام نفسه.
        self.assertEqual(len(statement["advance_lines"]), 1)
        self.assertEqual(statement["advance_closing_balance"], "60.00")
        self.assertEqual(statement["summary"]["due"], "60.00")
        self.assertEqual(statement["summary"]["advance"], "60.00")
        self.assertEqual(statement["summary"]["net"], "0.00")

    def test_statement_of_a_partly_allocated_supplier_payment_ties_to_the_ledger(self):
        invoice = self._purchase_invoice("P-STMT", "100")
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.bank,
            payment_date=self.today,
            amount=Decimal("100"),
            user=self.user,
            allocations=[{"invoice": invoice.pk, "amount": "40"}],
            manual_allocations=True,
            confirm_negative_treasury=True,
        )
        statement = partner_statement(self.company, "supplier", self.supplier, self.today, self.today, branch=None)
        self.assertEqual(len(statement["lines"]), 3)
        self.assertEqual(statement["closing_balance"], "60.00")
        self.assertEqual(statement["advance_closing_balance"], "60.00")
        self.assertEqual(statement["summary"]["net"], "0.00")

    def test_statement_line_shows_the_invoice_it_settled(self):
        invoice = self._invoice("S-RECON", "500")
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.bank,
            amount=Decimal("500"),
            allocations=[{"invoice": invoice.pk, "amount": "500"}],
            created_by=self.user,
            manual_allocations=True,
        )
        recon = BankReconciliation.objects.create(
            company=self.company,
            treasury_account=self.bank,
            year=self.today.year,
            month=self.today.month,
            statement_balance=Decimal("0"),
            created_by=self.user,
        )
        line = StatementLine.objects.create(
            reconciliation=recon,
            line_date=self.today,
            description="إيداع عميل",
            amount=Decimal("500"),
            matched_entry=receipt.treasury_transaction.journal_entry,
        )
        rows = statement_line_invoices([line]).get(line.matched_entry_id, [])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["invoice_number"], "S-RECON")
        self.assertEqual(rows[0]["document_number"], receipt.number)

    def test_manual_entry_line_has_no_invoices(self):
        from accounting.services import post_journal

        entry = post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد يدوي",
            lines=[
                {"account": get_account(self.company, "1010"), "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            created_by=self.user,
        )
        recon = BankReconciliation.objects.create(
            company=self.company,
            treasury_account=self.bank,
            year=self.today.year,
            month=self.today.month,
            statement_balance=Decimal("0"),
            created_by=self.user,
        )
        line = StatementLine.objects.create(
            reconciliation=recon,
            line_date=self.today,
            description="بند بقيد يدوي",
            amount=Decimal("100"),
            matched_entry=entry,
        )
        self.assertEqual(statement_line_invoices([line]), {})
