"""إعادة تحصيل شيك وارد مؤجل ارتد: أثر المستند يرجّع، والأرقام ما تتغيّرش."""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.models import JournalEntry, JournalLine
from accounting.services import EFFECTIVE_STATUSES, accounting_settings, get_account
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.services import create_customer_with_opening
from reports.services import ar_aging, partner_statement
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import customer_outstanding, post_sales_invoice
from treasury.models import TreasuryAccount

from .models import Cheque
from .services import bounce_cheque, clear_cheque, create_cheque, deposit_cheque


class RecollectPostDatedChequeTests(TestCase):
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
            name="بنك إعادة التحصيل",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل إعادة التحصيل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف إعادة التحصيل",
            sku="P-RC1",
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
            source_id="rc1",
        )
        settings_row = accounting_settings(cls.company)
        settings_row.notes_receivable_account = get_account(cls.company, "1120")
        settings_row.save(update_fields=["notes_receivable_account"])

    def _balance(self, code):
        account = get_account(self.company, code)
        agg = JournalLine.objects.filter(account=account, entry__status__in=EFFECTIVE_STATUSES).aggregate(
            debit=Sum("debit"), credit=Sum("credit")
        )
        return (agg["debit"] or Decimal("0")) - (agg["credit"] or Decimal("0"))

    def _invoice(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-RC1",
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

    def _cheque(self, invoice):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="CH-RC1",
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

    def _balances(self):
        return (self._balance("1100"), self._balance("1120"), self._balance("1010"))

    def test_recollection_keeps_the_post_dated_receipt_entry(self):
        invoice = self._invoice()
        cheque = self._cheque(invoice)
        clear_cheque(
            cheque, user=self.user, treasury_account=self.bank, clear_date=self.today, confirm_early_collection=True
        )
        cheque.refresh_from_db()
        first_receipt_entry = cheque.post_dated_receipt_entry_id
        self.assertIsNotNone(first_receipt_entry)
        after_first_clearance = self._balances()
        self.assertEqual(after_first_clearance, (Decimal("0.00"), Decimal("0.00"), Decimal("10000.00")))

        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        clear_cheque(
            cheque, user=self.user, treasury_account=self.bank, clear_date=self.today, confirm_early_collection=True
        )
        cheque.refresh_from_db()

        # الأرقام ما اتغيّرتش: نفس أرصدة التحصيل الأول.
        self.assertEqual(self._balances(), after_first_clearance)
        # وأثر المستند رجع: الشيك لسه مربوط بقيد استلام قائم.
        self.assertIsNotNone(cheque.post_dated_receipt_entry_id)
        entry = JournalEntry.objects.get(pk=cheque.post_dated_receipt_entry_id)
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        # والشيك يظهر في تقارير الشيك المؤجل.
        self.assertTrue(
            Cheque.objects.filter(pk=cheque.pk, post_dated_receipt_entry__isnull=False).exists()
        )
        # ومفيش إيصال عميل عادي اتكوّن بدل المسار المؤجل.
        self.assertIsNone(cheque.clearance_receipt_id)

    def test_reports_agree_after_recollection(self):
        invoice = self._invoice()
        cheque = self._cheque(invoice)
        clear_cheque(
            cheque, user=self.user, treasury_account=self.bank, clear_date=self.today, confirm_early_collection=True
        )
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        clear_cheque(
            cheque, user=self.user, treasury_account=self.bank, clear_date=self.today, confirm_early_collection=True
        )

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
        self.assertEqual((aging, outstanding, statement), (Decimal("0.00"),) * 3)
        self.assertEqual(self._balance("1100"), Decimal("0.00"))
        self.assertEqual(self._balance("1120"), Decimal("0.00"))
