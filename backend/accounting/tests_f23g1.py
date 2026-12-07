"""fixes23 G1: عكس القيد، إقفال السنة، الحساب المعطّل، أب الشجرة."""

import datetime
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.closing import pre_close_check
from accounting.models import ChartOfAccount, JournalEntry
from accounting.serializers import ChartOfAccountSerializer
from accounting.services import get_account, post_journal, reverse_journal
from accounting.tests import make_company
from core.services import create_company_with_setup, create_fiscal_year
from partners.services import create_customer_with_opening
from retail.models import SalesInvoice


class Fixes23G1Tests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.today = datetime.date.today()
        self.cash = get_account(self.company, "1000")
        self.revenue = get_account(self.company, "4000")

    def _entry(self, amount="500"):
        return post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد اختبار",
            lines=[
                {"account": self.cash, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": self.revenue, "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
        )

    def test_stale_copy_cannot_reverse_twice(self):
        entry = self._entry()
        stale = JournalEntry.objects.get(pk=entry.pk)
        reverse_journal(entry, created_by=self.user)
        # النسخة القديمة ما زالت POSTED في الذاكرة — القفل وإعادة
        # القراءة يجب أن يرفضا العكس الثاني.
        self.assertEqual(stale.status, JournalEntry.Status.POSTED)
        with self.assertRaises(ValueError):
            reverse_journal(stale, created_by=self.user)
        self.assertEqual(JournalEntry.objects.filter(reversal_of=entry).count(), 1)

    def test_unique_constraint_one_reversal_per_entry(self):
        entry = self._entry()
        reverse_journal(entry, created_by=self.user)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                JournalEntry.objects.create(
                    company=self.company,
                    number="JE-DUP-REV",
                    entry_date=self.today,
                    description="عكس ثانٍ مباشر",
                    reversal_of=entry,
                )

    def test_reversal_of_reversal_still_allowed(self):
        entry = self._entry()
        reversal = reverse_journal(entry, created_by=self.user)
        reverse_journal(reversal, created_by=self.user)
        self.assertEqual(JournalEntry.objects.filter(reversal_of__isnull=False).count(), 2)

    def test_approved_unposted_invoice_blocks_closing(self):
        fy = create_fiscal_year(self.company, 2024)
        branch = self.company.branches.filter(is_main=True).first()
        customer = create_customer_with_opening(company=self.company, name="عميل اختبار", opening_balance=0)
        SalesInvoice.objects.create(
            company=self.company,
            branch=branch,
            customer=customer,
            number="INV-APPR-1",
            invoice_date=datetime.date(2024, 3, 10),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            total=Decimal("100"),
        )
        blockers = pre_close_check(self.company, fy)
        kinds = [b["kind"] for b in blockers]
        self.assertIn("sales_invoices", kinds)
        blocker = next(b for b in blockers if b["kind"] == "sales_invoices")
        self.assertIn("معتمدة", blocker["title"])

    def test_posting_to_inactive_account_rejected(self):
        self.revenue.is_active = False
        self.revenue.save(update_fields=["is_active"])
        with self.assertRaises(ValueError) as ctx:
            self._entry()
        self.assertIn("معطّل", str(ctx.exception))
        self.assertEqual(JournalEntry.objects.count(), 0)

    def test_posting_by_code_to_inactive_account_rejected(self):
        ChartOfAccount.objects.filter(company=self.company, code="4000").update(is_active=False)
        with self.assertRaises(ValueError):
            post_journal(
                company=self.company,
                entry_date=self.today,
                description="قيد بكود",
                lines=[
                    {"account": "1000", "debit": Decimal("10")},
                    {"account": "4000", "credit": Decimal("10")},
                ],
            )

    def test_parent_from_other_company_rejected(self):
        other = create_company_with_setup(name="شركة أخرى")
        foreign_parent = ChartOfAccount.objects.create(
            company=other, code="9000", name_ar="أب غريب", kind=ChartOfAccount.Kind.ASSET
        )
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(
            "/api/accounting/accounts/",
            {"code": "9100", "name_ar": "حساب", "kind": "asset", "parent": foreign_parent.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(ChartOfAccount.objects.filter(company=self.company, code="9100").exists())

    def test_parent_same_company_accepted_and_update_checked(self):
        parent = ChartOfAccount.objects.create(
            company=self.company, code="9200", name_ar="أب", kind=ChartOfAccount.Kind.ASSET
        )
        child = ChartOfAccount.objects.create(
            company=self.company, code="9201", name_ar="ابن", kind=ChartOfAccount.Kind.ASSET
        )
        serializer = ChartOfAccountSerializer(child, data={"parent": parent.pk}, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        other = create_company_with_setup(name="شركة ثالثة")
        foreign = ChartOfAccount.objects.create(
            company=other, code="9200", name_ar="أب غريب", kind=ChartOfAccount.Kind.ASSET
        )
        serializer = ChartOfAccountSerializer(child, data={"parent": foreign.pk}, partial=True)
        self.assertFalse(serializer.is_valid())
        self.assertIn("parent", serializer.errors)
