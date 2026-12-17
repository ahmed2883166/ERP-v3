"""أحداث التدقيق المالي الأساسي: الخزينة، مطابقة البنك، الإقرار الضريبي، والمواقع.

هذه الدوال كانت مسجّلة من الواجهة فقط (أو غير مسجّلة أصلًا)، فمسار الخدمة
نفسه — سكربت أو خدمة أخرى — كان يمرّ بلا أثر. التسجيل الآن في الخدمة،
والواجهة لا تكرره.
"""

import calendar
import datetime
from decimal import Decimal

from accounting.services import get_account
from audit.models import AuditLog
from modules.tests import make_company
from reconciliation.services import (
    add_statement_line,
    create_reconciliation,
    delete_statement_line,
    match_statement_line,
    unmatch_statement_line,
)
from tax.services import create_vat_return, refresh_vat_return
from treasury.models import TreasuryAccount, TreasuryTransfer
from treasury.services import (
    create_treasury_transfer_draft,
    post_existing_treasury_transfer,
    post_treasury_transaction,
    post_treasury_transfer,
    reverse_treasury_transfer,
)
from warehouses.models import Warehouse
from warehouses.services import create_location


def events(company, resource_type, object_id=None):
    qs = AuditLog.objects.filter(company=company, resource_type=resource_type)
    if object_id is not None:
        qs = qs.filter(object_id=object_id)
    return list(qs.order_by("pk"))


class TreasuryEventsTestsMixin:
    def _accounts(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("5000"),
            current_balance=Decimal("5000"),
        )


from django.test import TestCase  # noqa: E402


class TreasuryTransactionAuditTests(TreasuryEventsTestsMixin, TestCase):
    def setUp(self):
        self._accounts()

    def test_posting_from_the_service_is_logged_once(self):
        txn = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("700"),
            transaction_date=datetime.date.today(),
            description="قبض نقدي",
            counterpart_account=get_account(self.company, "1100"),
            created_by=self.user,
        )
        rows = events(self.company, "treasury_transaction", txn.pk)
        self.assertEqual(len(rows), 1, [e.details for e in rows])
        self.assertEqual(rows[0].action, "post")
        self.assertEqual(rows[0].user, self.user)
        self.assertEqual(Decimal(rows[0].details["amount"]), Decimal("700"))
        self.assertEqual(rows[0].details["kind"], "RECEIPT")


class TreasuryTransferAuditTests(TreasuryEventsTestsMixin, TestCase):
    def setUp(self):
        self._accounts()

    def _transfer(self):
        return post_treasury_transfer(
            company=self.company,
            from_account=self.cash,
            to_account=self.bank,
            amount=Decimal("1500"),
            transfer_date=datetime.date.today(),
            description="تحويل اختبار",
            created_by=self.user,
        )

    def test_direct_post_logs_only_the_post_event(self):
        transfer = self._transfer()
        rows = events(self.company, "treasury_transfer", transfer.pk)
        self.assertEqual([e.action for e in rows], ["post"], [e.details for e in rows])
        self.assertEqual(rows[0].user, self.user)
        self.assertEqual(Decimal(rows[0].details["amount"]), Decimal("1500"))
        self.assertEqual(rows[0].details["from_account"], self.cash.pk)

    def test_draft_create_then_post_and_reverse_are_logged(self):
        draft = create_treasury_transfer_draft(
            company=self.company,
            from_account=self.cash,
            to_account=self.bank,
            amount=Decimal("900"),
            transfer_date=datetime.date.today(),
            created_by=self.user,
        )
        self.assertEqual([e.action for e in events(self.company, "treasury_transfer", draft.pk)], ["create"])

        posted = post_existing_treasury_transfer(draft, created_by=self.user)
        reverse_treasury_transfer(posted, created_by=self.user)
        rows = events(self.company, "treasury_transfer", draft.pk)
        self.assertEqual([e.action for e in rows], ["create", "post", "reverse"], [e.details for e in rows])
        self.assertEqual(
            TreasuryTransfer.objects.get(pk=draft.pk).status,
            TreasuryTransfer.Status.REVERSED if hasattr(TreasuryTransfer.Status, "REVERSED") else "POSTED",
        )


class ReconciliationAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("1000"),
            current_balance=Decimal("1000"),
        )
        today = datetime.date.today()
        cls.start = datetime.date(today.year, today.month, 1)
        cls.end = datetime.date(today.year, today.month, calendar.monthrange(today.year, today.month)[1])
        cls.recon = create_reconciliation(
            company=cls.company,
            treasury_account=cls.bank,
            year=today.year,
            month=today.month,
            statement_balance=Decimal("1000"),
            created_by=cls.user,
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.bank.refresh_from_db()
        self.recon.refresh_from_db()

    def test_statement_line_lifecycle_is_logged(self):
        line = add_statement_line(
            recon=self.recon,
            line_date=self.start,
            description="إيداع بالكشف",
            amount=Decimal("500"),
            user=self.user,
        )
        added = [
            e
            for e in events(self.company, "bank_reconciliation", self.recon.pk)
            if e.details.get("event") == "statement_line_added"
        ]
        self.assertEqual(len(added), 1, [e.details for e in events(self.company, "bank_reconciliation", self.recon.pk)])
        self.assertEqual(Decimal(added[0].details["amount"]), Decimal("500"))

        entry = post_treasury_transaction(
            company=self.company,
            treasury_account=self.bank,
            kind="RECEIPT",
            amount=Decimal("500"),
            transaction_date=self.start,
            description="قبض بنكي",
            counterpart_account=get_account(self.company, "1100"),
            created_by=self.user,
        ).journal_entry
        match_statement_line(recon=self.recon, line=line, journal_entry=entry, user=self.user)
        matched = [
            e
            for e in events(self.company, "bank_reconciliation", self.recon.pk)
            if e.details.get("event") == "statement_line_matched"
        ]
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0].details["journal_entry"], entry.pk)

        unmatch_statement_line(recon=self.recon, line=line, user=self.user)
        delete_statement_line(recon=self.recon, line=line, user=self.user)
        rows = [e.details.get("event") for e in events(self.company, "bank_reconciliation", self.recon.pk)]
        self.assertIn("statement_line_unmatched", rows)
        self.assertIn("statement_line_deleted", rows)


class VatReturnAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        today = datetime.date.today()
        cls.start = datetime.date(today.year, today.month, 1)
        cls.end = datetime.date(today.year, today.month, calendar.monthrange(today.year, today.month)[1])

    def test_create_and_refresh_are_logged(self):
        vat = create_vat_return(self.company, self.start, self.end, user=self.user)
        created = events(self.company, "vat_return", vat.pk)
        self.assertEqual([e.action for e in created], ["create"], [e.details for e in created])
        self.assertEqual(created[0].user, self.user)
        self.assertEqual(created[0].label, vat.period_key)

        refresh_vat_return(vat)
        rows = events(self.company, "vat_return", vat.pk)
        self.assertEqual([e.action for e in rows], ["create", "update"])
        self.assertEqual(rows[-1].details["event"], "vat_return_refreshed")


class StorageLocationAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.warehouse = Warehouse.objects.create(company=cls.company, branch=cls.branch, name="مخزن رئيسي", code="WH1")

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.warehouse.refresh_from_db()

    def test_location_creation_is_logged(self):
        location = create_location(company=self.company, warehouse=self.warehouse, code="A1", name="رف", user=self.user)
        rows = events(self.company, "storage_location", location.pk)
        self.assertEqual(len(rows), 1, [e.details for e in rows])
        self.assertEqual(rows[0].action, "create")
        self.assertEqual(rows[0].user, self.user)
        self.assertEqual(rows[0].details["warehouse"], self.warehouse.pk)
