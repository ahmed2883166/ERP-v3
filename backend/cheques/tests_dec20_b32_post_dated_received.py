"""بند ٣٢: الشيك الوارد المؤجل — أوراق قبض من ربط الحسابات."""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import EFFECTIVE_STATUSES, accounting_settings, get_account
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import post_sales_invoice
from treasury.models import TreasuryAccount

from .models import Cheque
from .services import clear_cheque, create_cheque

NOTES = "1120"


class PostDatedReceivedTests(TestCase):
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
            name="بنك بند ٣٢",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل بند ٣٢", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف بند ٣٢",
            sku="P-B32",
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
            source_id="b32",
        )
        settings_row = accounting_settings(cls.company)
        settings_row.notes_receivable_account = get_account(cls.company, NOTES)
        settings_row.save(update_fields=["notes_receivable_account"])

    def _balance(self, code):
        account = get_account(self.company, code)
        agg = JournalLine.objects.filter(account=account, entry__status__in=EFFECTIVE_STATUSES).aggregate(
            debit=Sum("debit"), credit=Sum("credit")
        )
        return (agg["debit"] or Decimal("0")) - (agg["credit"] or Decimal("0"))

    def _invoice(self, number="SI-B32"):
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
            quantity=Decimal("100"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def _received(self, number="CH-B32"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("10000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=30),
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def _invoice_dated(self, number, amount, days_old):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today - datetime.timedelta(days=days_old),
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

    def test_clearance_applies_the_allocation_the_user_edited(self):
        from reports.services import ar_aging

        old_invoice = self._invoice_dated("SI-B32-OLD", Decimal("7000"), 120)
        new_invoice = self._invoice_dated("SI-B32-NEW", Decimal("5000"), 5)
        cheque = self._received("CH-B32-ALLOC")
        due = self.today + datetime.timedelta(days=30)
        with override_settings(TEST_TODAY=due):
            clear_cheque(
                cheque,
                user=self.user,
                treasury_account=self.bank,
                clear_date=due,
                allocations=[
                    {"invoice": old_invoice.pk, "amount": "2000"},
                    {"invoice": new_invoice.pk, "amount": "8000"},
                ],
            )
        report = ar_aging(self.company, due)
        # توزيع المستخدم نُفِّذ: 2000 على الأقدم، ثم 5000 على الأحدث (مبلغه
        # كله)، والباقي 3000 يعود FIFO على الأقدم — فيبقى 2000 على الأقدم.
        # FIFO بلا خطة كان سيسدّد الأقدم 7000 كاملة ويترك 2000 على الأحدث.
        self.assertEqual(Decimal(report["buckets"]["over_90"]), Decimal("2000.00"))
        self.assertEqual(Decimal(report["buckets"]["1_30"]), Decimal("0.00"))

    def test_clearance_rewrites_the_plan_with_the_edited_allocation(self):
        """بند ٣٢: توزيع شاشة التحصيل يُكتب على خطة الشيك — الأعمار تُقرأ منها.

        قبل الإصلاح كان التوزيع يُتحقَّق منه ثم يُهمل، فتبقى الخطة كما
        وُضعت عند الاستلام (FIFO) وتخالف ما أدخله المستخدم.
        """
        from .models import ChequeAllocation

        old_invoice = self._invoice_dated("SI-B32-PLAN-OLD", Decimal("7000"), 120)
        new_invoice = self._invoice_dated("SI-B32-PLAN-NEW", Decimal("5000"), 5)
        cheque = self._received("CH-B32-PLAN")
        due = self.today + datetime.timedelta(days=30)
        with override_settings(TEST_TODAY=due):
            clear_cheque(
                cheque,
                user=self.user,
                treasury_account=self.bank,
                clear_date=due,
                allocations=[
                    {"invoice": old_invoice.pk, "amount": "2000"},
                    {"invoice": new_invoice.pk, "amount": "8000"},
                ],
            )
        rows = {row.invoice_id: row.amount for row in ChequeAllocation.objects.filter(cheque=cheque).order_by("id")}
        self.assertEqual(rows, {old_invoice.pk: Decimal("2000.00"), new_invoice.pk: Decimal("8000.00")})

    def test_settlement_read_helper_does_not_write(self):
        """دالة حساب سداد الشيك المؤجل قراءة فقط — لذلك لا حدث تدقيق لها."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from retail.services import post_dated_settled_on_invoice

        invoice = self._invoice("SI-B32-READ")
        self._received("CH-B32-READ")
        with CaptureQueriesContext(connection) as ctx:
            post_dated_settled_on_invoice(self.company, invoice)
        writes = [
            q["sql"]
            for q in ctx.captured_queries
            if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
        ]
        self.assertEqual(writes, [])

    def test_allocation_to_another_customer_invoice_is_refused(self):
        other = create_customer_with_opening(company=self.company, name="عميل آخر ٣٢", opening_balance=0)
        foreign = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=other,
            number="SI-B32-FOREIGN",
            invoice_date=self.today - datetime.timedelta(days=10),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=foreign,
            product=self.product,
            quantity=Decimal("100"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(foreign, created_by=self.user)
        cheque = self._received("CH-B32-FOREIGN")
        due = self.today + datetime.timedelta(days=30)
        with override_settings(TEST_TODAY=due):
            with self.assertRaises(ValueError) as ctx:
                clear_cheque(
                    cheque,
                    user=self.user,
                    treasury_account=self.bank,
                    clear_date=due,
                    allocations=[{"invoice": foreign.pk, "amount": "10000"}],
                )
        self.assertIn("لا تخص العميل", str(ctx.exception))
        cheque.refresh_from_db()
        self.assertNotEqual(cheque.status, Cheque.Status.CLEARED)

    def test_receipt_posts_one_entry_with_no_bank_line(self):
        self._invoice()
        self.bank.refresh_from_db()
        bank_before = self.bank.current_balance
        cheque = self._received()
        self.assertIsNotNone(cheque.post_dated_receipt_entry_id)
        # قيد واحد: مدين أوراق قبض / دائن العميل — وصفر سطر على البنك.
        self.assertEqual(self._balance("1100"), Decimal("0"))
        self.assertEqual(self._balance(NOTES), Decimal("10000"))
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, bank_before)

    def test_notes_total_matches_uncollected_received_cheques(self):
        self._received("CH-B32-1")
        self._received("CH-B32-2")
        self.assertEqual(self._balance(NOTES), Decimal("20000"))

    def test_clearance_moves_notes_to_bank(self):
        self._invoice("SI-B32-C")
        cheque = self._received("CH-B32-C")
        due = self.today + datetime.timedelta(days=30)
        with override_settings(TEST_TODAY=due):
            clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=due)
        self.assertEqual(self._balance(NOTES), Decimal("0"))
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, Decimal("60000"))

    def test_missing_link_refuses_the_operation(self):
        settings_row = accounting_settings(self.company)
        settings_row.notes_receivable_account = None
        settings_row.save(update_fields=["notes_receivable_account"])
        with self.assertRaises(ValueError) as ctx:
            self._received("CH-B32-N")
        self.assertIn("أوراق قبض", str(ctx.exception))


class PostDatedReceivedApiGuardTests(TestCase):
    """بند ٣٢: غياب ربط «أوراق قبض» يرفض الطلب برسالة عربية — لا 500 ولا شيك."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك ٣٢ API",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل ٣٢ API", opening_balance=0)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_missing_notes_link_returns_400_and_creates_nothing(self):
        from accounting.models import JournalEntry

        settings_row = accounting_settings(self.company)
        settings_row.notes_receivable_account = None
        settings_row.save(update_fields=["notes_receivable_account"])
        before_entries = JournalEntry.objects.filter(company=self.company).count()
        res = self.client.post(
            "/api/cheques/cheques/",
            {
                "kind": "RECEIVED",
                "cheque_number": "CH-API-NOLINK",
                "bank_name": "بنك مصر",
                "amount": "10000",
                "issue_date": str(self.today),
                "due_date": str(self.today + datetime.timedelta(days=30)),
                "customer": self.customer.pk,
                "treasury_account": self.bank.pk,
                "allocate_to_balance": True,
            },
            format="json",
        )
        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn("أوراق قبض", str(res.data))
        self.assertFalse(Cheque.objects.filter(company=self.company, cheque_number="CH-API-NOLINK").exists())
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), before_entries)
