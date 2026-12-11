"""فرع قيد الخزينة يتبع فرع المستند (الإيصال/الدفعة) لا فرع حساب البنك.

قبل الإصلاح كانت `create_customer_receipt` و`post_supplier_payment` و
`create_supplier_advance` لا تمرّر `branch` إلى `post_treasury_transaction`،
فيسقط `_execute_treasury_posting` على `locked.branch` — أي فرع حساب البنك.
مع خزينة عامة بلا فرع (حساب الشركة) كان طرفا القيد بلا فرع، فلا يظهر
تحصيل الفرع ولا صرفه في ميزان الفرع أصلًا. النمط الصحيح موجود أصلًا في
`create_customer_advance` (تمرّر `branch=branch`).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import branch_line_q, effective_journal_lines, get_account, post_journal
from core.models import Branch
from modules.tests import make_company
from partners.models import Customer, Supplier
from purchasing.models import PurchaseInvoice
from purchasing.services import create_supplier_advance, create_supplier_payment
from retail.services import create_customer_receipt
from treasury.models import TreasuryAccount


class DocumentBranchJournalTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch1 = self.company.branches.filter(is_main=True).first()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        # خزينة عامة على مستوى الشركة: بلا فرع.
        self.shared_bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=None,
            name="بنك الشركة",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        self.branch_bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch2,
            name="بنك الفرع الثاني",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )
        self.customer = Customer.objects.create(company=self.company, name="عميل", opening_balance=Decimal("5000"))
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد", opening_balance=Decimal("0"))
        post_journal(
            company=self.company,
            entry_date=datetime.date.today(),
            description="فاتورة شراء اختبار",
            lines=[
                {"account": get_account(self.company, "1200"), "debit": Decimal("3000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2000"), "debit": Decimal("0"), "credit": Decimal("3000")},
            ],
            created_by=self.user,
        )
        self.purchase_invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch1,
            supplier=self.supplier,
            number="PI-DOC-1",
            status=PurchaseInvoice.Status.POSTED,
            invoice_date=datetime.date.today(),
            total=Decimal("3000"),
            subtotal=Decimal("3000"),
        )
        self.today = datetime.date.today()

    def _branch_cash_balance(self, branch):
        """رصيد البنك كما يظهر في تقارير الفرع (فرع السطر أو فرع القيد)."""
        lines = effective_journal_lines(self.company).filter(
            branch_line_q(branch), account=get_account(self.company, "1010")
        )
        return sum((line.debit - line.credit for line in lines), Decimal("0"))

    def test_customer_receipt_journal_takes_document_branch_on_shared_bank(self):
        self.assertEqual(self._branch_cash_balance(self.branch2), Decimal("0"))

        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch2,
            customer=self.customer,
            treasury_account=self.shared_bank,
            amount=Decimal("1000"),
            receipt_date=self.today,
            created_by=self.user,
        )

        entry = receipt.treasury_transaction.journal_entry
        self.assertEqual(entry.branch_id, self.branch2.pk)
        self.assertTrue(entry.lines.filter(branch=self.branch2).exists())
        self.assertFalse(entry.lines.filter(branch__isnull=True, entry__branch_id__isnull=True).exists())
        # الأثر الرقمي: القبض صار يظهر في ميزان الفرع.
        self.assertEqual(self._branch_cash_balance(self.branch2), Decimal("1000"))
        self.assertEqual(self._branch_cash_balance(self.branch1), Decimal("0"))

    def test_supplier_payment_journal_takes_document_branch_on_shared_bank(self):
        payment = create_supplier_payment(
            company=self.company,
            branch=self.branch2,
            supplier=self.supplier,
            treasury_account=self.shared_bank,
            payment_date=self.today,
            amount=Decimal("1000"),
            user=self.user,
        )

        entry = payment.treasury_transaction.journal_entry
        self.assertEqual(entry.branch_id, self.branch2.pk)
        self.assertTrue(entry.lines.filter(branch=self.branch2).exists())
        # الصرف صار يظهر سالبًا في ميزان الفرع.
        self.assertEqual(self._branch_cash_balance(self.branch2), Decimal("-1000"))

    def test_supplier_advance_journal_takes_document_branch_on_shared_bank(self):
        advance = create_supplier_advance(
            company=self.company,
            branch=self.branch2,
            supplier=self.supplier,
            treasury_account=self.shared_bank,
            amount=Decimal("500"),
            advance_date=self.today,
            user=self.user,
        )

        entry = advance.treasury_transaction.journal_entry
        self.assertEqual(entry.branch_id, self.branch2.pk)
        self.assertEqual(self._branch_cash_balance(self.branch2), Decimal("-500"))

    def test_bank_owned_by_branch_keeps_account_branch(self):
        # حساب البنك له فرع: القيد على فرع الحساب كما كان (والخدمة تفرض
        # أن يطابق فرع المستند فرع الحساب أصلًا).
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch2,
            customer=self.customer,
            treasury_account=self.branch_bank,
            amount=Decimal("700"),
            receipt_date=self.today,
            created_by=self.user,
        )
        entry = receipt.treasury_transaction.journal_entry
        self.assertEqual(entry.branch_id, self.branch2.pk)
        self.assertEqual(self._branch_cash_balance(self.branch2), Decimal("700"))
