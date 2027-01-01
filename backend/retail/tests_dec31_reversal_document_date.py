"""عكس المرتجع بتاريخ يسبق قيده: تاريخ واحد للقيد والمخزون وفروق التكلفة.

العيب: ``reverse_sales_return`` ترفع تاريخ العكس إلى تاريخ قيد المرتجع ثم
تستخدم التاريخ المرفوع في حركة المخزون وفروق التكلفة، لكنها تمرّر إلى
``reverse_journal`` التاريخ المطلوب غير المرفوع — فيرفض القيد «لا يسبق
الأصل» وتفشل العملية بعد أن قررت تاريخها (والذرية تمنع نصف ترحيل).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesReturn, StockMovement
from retail.services import post_sales_invoice, post_sales_return, reverse_sales_invoice, reverse_sales_return
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

RETURN_DATE = datetime.date(2026, 2, 10)


def make_company():
    company = create_company_with_setup(name="شركة تاريخ عكس المستند")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class ReversalDocumentDateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=Decimal("0"))
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="REV-DOC-DATE-1",
            purchase_price=Decimal("400"),
            sale_price=Decimal("1000"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("20"),
            unit_cost=Decimal("400"),
            created_by=cls.user,
            movement_date=datetime.date(2026, 1, 1),
        )
        cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        post_treasury_transaction(
            company=cls.company,
            treasury_account=cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("5000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل",
            created_by=cls.user,
        )

    def _posted_return(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=RETURN_DATE,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        invoice.lines.create(
            product=self.product,
            quantity=Decimal("2"),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=RETURN_DATE,
        )
        sales_return.lines.create(
            product=self.product,
            invoice_line=invoice.lines.first(),
            quantity=Decimal("1"),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_sales_return(sales_return, created_by=self.user)
        sales_return.refresh_from_db()
        return sales_return

    def test_backdated_reversal_posts_journal_and_stock_on_the_adjusted_date(self):
        """عكس بتاريخ أقدم من قيد المرتجع: القيد والمخزون على تاريخ القيد الأصلي."""
        sales_return = self._posted_return()
        original_entry = sales_return.journal_entry
        self.assertEqual(original_entry.entry_date, RETURN_DATE)
        earlier_than_original = datetime.date(2026, 1, 5)

        reverse_sales_return(sales_return, created_by=self.user, reason="تصحيح", entry_date=earlier_than_original)

        reversal_entry = JournalEntry.objects.get(reversal_of=original_entry)
        self.assertEqual(
            reversal_entry.entry_date,
            RETURN_DATE,
            "قيد العكس لازم يقع على التاريخ الذي قررته الدالة (تاريخ القيد الأصلي) لا على تاريخ الطلب",
        )
        movements = StockMovement.objects.filter(company=self.company, source_type="sales_return_reverse")
        self.assertTrue(movements.exists(), "لا حركة مخزون للعكس")
        self.assertEqual(
            {row.movement_date for row in movements},
            {RETURN_DATE},
            "حركة المخزون لازم تكون على نفس تاريخ قيد العكس",
        )

    def test_normal_reversal_posts_both_sides_on_the_requested_date(self):
        """عكس بتاريخ لاحق للمرتجع: القيد والمخزون على التاريخ المطلوب نفسه."""
        sales_return = self._posted_return()
        original_entry = sales_return.journal_entry
        reversal_date = datetime.date(2026, 3, 15)

        reverse_sales_return(sales_return, created_by=self.user, reason="خطأ", entry_date=reversal_date)

        reversal_entry = JournalEntry.objects.get(reversal_of=original_entry)
        self.assertEqual(reversal_entry.entry_date, reversal_date)
        movements = StockMovement.objects.filter(company=self.company, source_type="sales_return_reverse")
        self.assertEqual({row.movement_date for row in movements}, {reversal_date})

    def test_backdated_invoice_reversal_posts_journal_and_stock_on_the_adjusted_date(self):
        """عكس فاتورة بتاريخ أقدم من قيدها: نفس القاعدة — قيد ومخزون بتاريخ واحد."""
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=RETURN_DATE,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        invoice.lines.create(
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        original_entry = invoice.journal_entry

        reverse_sales_invoice(
            invoice,
            created_by=self.user,
            reason="تصحيح",
            entry_date=datetime.date(2026, 1, 5),
        )

        reversal_entry = JournalEntry.objects.get(reversal_of=original_entry)
        self.assertEqual(reversal_entry.entry_date, RETURN_DATE)
        movements = StockMovement.objects.filter(company=self.company, source_type="sales_invoice_reverse")
        self.assertEqual({row.movement_date for row in movements}, {RETURN_DATE})
