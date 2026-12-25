"""أداء وعرض فواتير بند كشف البنك: بند ← قيد ← حركة خزينة ← إيصال/دفعة ← فواتير.

المسار كله من الموديل القائم (لا حقل جديد ولا هجرة)، والقياس هنا يثبت
أن الصفحة لا تدفع استعلامًا لكل بند.
"""

import datetime
import time
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from partners.services import create_customer_with_opening
from reconciliation.models import BankReconciliation, StatementLine
from reconciliation.services import statement_line_invoices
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

    def _recon(self):
        return BankReconciliation.objects.create(
            company=self.company,
            treasury_account=self.bank,
            year=self.today.year,
            month=self.today.month,
            statement_balance=Decimal("0"),
            created_by=self.user,
        )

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
        recon = self._recon()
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
        self.assertEqual(rows[0]["invoice_side"], "sales")
        self.assertEqual(rows[0]["document_number"], receipt.number)
        self.assertEqual(rows[0]["amount"], "500.00")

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
        recon = self._recon()
        line = StatementLine.objects.create(
            reconciliation=recon,
            line_date=self.today,
            description="بند بقيد يدوي",
            amount=Decimal("100"),
            matched_entry=entry,
        )
        self.assertEqual(statement_line_invoices([line]), {})

    def test_page_of_200_lines_uses_a_fixed_number_of_queries(self):
        """٢٠٠ بند مطابَق: عدد الاستعلامات ثابت، والزمن يُقاس ويُطبع."""
        recon = self._recon()
        for index in range(200):
            invoice = self._invoice(f"S-P{index}", "100")
            receipt = create_customer_receipt(
                company=self.company,
                branch=self.branch,
                customer=self.customer,
                treasury_account=self.bank,
                amount=Decimal("100"),
                allocations=[{"invoice": invoice.pk, "amount": "100"}],
                created_by=self.user,
                manual_allocations=True,
            )
            StatementLine.objects.create(
                reconciliation=recon,
                line_date=self.today,
                description=f"إيداع {index}",
                amount=Decimal("100"),
                matched_entry=receipt.treasury_transaction.journal_entry,
            )
        lines = list(recon.statement_lines.all())
        start = time.perf_counter()
        with self.assertNumQueries(5):
            rows = statement_line_invoices(lines)
        elapsed_ms = (time.perf_counter() - start) * 1000
        self.assertEqual(len(rows), 200)
        self.assertLess(elapsed_ms, 300, f"استعلامات بند الكشف أبطأ من الميزانية: {elapsed_ms:.0f}ms")
        print(f"\n[perf] 200 statement lines → {elapsed_ms:.1f} ms (5 queries)")
