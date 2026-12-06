"""fixes11c بند 3 — فرع الإيصال/الدفعة/المستند يجب أن يتبع الشركة.

خزينة مشتركة بلا فرع كانت تمرّر فرعًا من شركة أخرى لأن الفحص
الوحيد كان تطابق فرع الإيصال مع فرع الخزينة (وكلاهما بلا فرع
أو الفرع أجنبي). الفحص الآن صريح على branch.company_id.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import get_account, seed_default_chart
from core.services import create_company_with_setup, create_fiscal_year
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, SupplierPayment
from purchasing.services import create_supplier_payment, post_purchase_invoice
from retail.models import CustomerReceipt, SalesInvoice
from retail.services import create_customer_receipt, post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount


class BranchCompanyValidationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        other = create_company_with_setup(name="شركة أخرى", currency_code="EGP", country="EG")
        seed_default_chart(other)
        self.foreign_branch = other.branches.filter(is_main=True).first()
        self.assertIsNotNone(self.foreign_branch)
        # خزينة مشتركة بلا فرع — هي الثغرة الأصلية.
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق المشترك",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=None,
            current_balance=Decimal("100000"),
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=Decimal("5000"))
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=Decimal("5000"))

    def test_receipt_foreign_branch_refused(self):
        journals_before = JournalEntry.objects.filter(company=self.company).count()
        with self.assertRaisesMessage(ValueError, "لا يتبع هذه الشركة"):
            create_customer_receipt(
                company=self.company,
                branch=self.foreign_branch,
                customer=self.customer,
                treasury_account=self.cash,
                amount=Decimal("1000"),
                receipt_date=datetime.date.today(),
                created_by=self.user,
            )
        self.assertEqual(CustomerReceipt.objects.filter(company=self.company).count(), 0)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), journals_before)

    def test_supplier_payment_foreign_branch_refused(self):
        journals_before = JournalEntry.objects.filter(company=self.company).count()
        with self.assertRaisesMessage(ValueError, "لا يتبع هذه الشركة"):
            create_supplier_payment(
                company=self.company,
                branch=self.foreign_branch,
                supplier=self.supplier,
                treasury_account=self.cash,
                payment_date=datetime.date.today(),
                amount=Decimal("1000"),
                user=self.user,
            )
        self.assertEqual(SupplierPayment.objects.filter(company=self.company).count(), 0)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), journals_before)

    def test_own_branch_receipt_still_works(self):
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("1000"),
            receipt_date=datetime.date.today(),
            created_by=self.user,
        )
        self.assertEqual(receipt.branch_id, self.branch.pk)

    def test_sales_invoice_foreign_branch_refused_at_posting(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.foreign_branch,
            customer=self.customer,
            number="INV-X1",
            invoice_date=datetime.date.today(),
        )
        with self.assertRaisesMessage(ValueError, "لا يتبع شركة الفاتورة"):
            post_sales_invoice(invoice, created_by=self.user)

    def test_purchase_invoice_foreign_branch_refused_at_posting(self):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.foreign_branch,
            supplier=self.supplier,
            number="PINV-X1",
            invoice_date=datetime.date.today(),
        )
        with self.assertRaisesMessage(ValueError, "لا يتبع شركة الفاتورة"):
            post_purchase_invoice(invoice, user=self.user)
