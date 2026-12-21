"""دفعة 3 (متوسطة) — خزينة/تسوية/إقفال: مقابل رقابي، استثناءات، مانع إقفال، تسوية عملة."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import pre_close_check
from accounting.services import get_account
from cheques.models import Cheque
from core.services import create_fiscal_year
from reconciliation.services import documents_without_entries
from retail.tests import make_company
from treasury.models import TreasuryAccount
from treasury.serializers import TreasuryTransactionCreateSerializer
from treasury.services import assert_manual_counterpart_allowed, settle_closed_fx_position


class Fix3TreasuryTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        for year in (self.today.year - 1, self.today.year, self.today.year + 1):
            create_fiscal_year(self.company, year)
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك دفعة3",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            branch=self.branch,
            current_balance=Decimal("50000"),
        )

    def test_manual_counterpart_control_account_refused(self):
        with self.assertRaises(ValueError):
            assert_manual_counterpart_allowed(get_account(self.company, "1100"))
        # حساب مصروف عادي يمر.
        assert_manual_counterpart_allowed(get_account(self.company, "6000"))
        serializer = TreasuryTransactionCreateSerializer(
            data={
                "treasury_account": self.bank.pk,
                "kind": "RECEIPT",
                "amount": "1000",
                "counterpart_account": get_account(self.company, "1100").pk,
            },
            context={"company": self.company},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("counterpart_account", serializer.errors)

    def test_exceptions_include_issued_and_old_deposit(self):
        Cheque.objects.create(
            company=self.company,
            branch=self.branch,
            kind=Cheque.Kind.ISSUED,
            cheque_number="F3-ISS",
            bank_name="بنك مصر",
            amount=Decimal("7000"),
            issue_date=self.today - datetime.timedelta(days=90),
            due_date=self.today + datetime.timedelta(days=10),
            status=Cheque.Status.PENDING,
            treasury_account=self.bank,
        )
        Cheque.objects.create(
            company=self.company,
            branch=self.branch,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="F3-REC",
            bank_name="بنك مصر",
            amount=Decimal("9000"),
            issue_date=self.today - datetime.timedelta(days=90),
            due_date=self.today - datetime.timedelta(days=60),
            deposit_date=self.today - datetime.timedelta(days=60),
            status=Cheque.Status.UNDER_COLLECTION,
            treasury_account=self.bank,
        )
        rows = documents_without_entries(
            self.company,
            self.bank,
            self.today.replace(day=1),
            self.today,
        )
        docs = {row["document"] for row in rows}
        self.assertIn("شيك صادر F3-ISS", docs)
        self.assertIn("شيك وارد F3-REC", docs)

    def test_closing_blocker_inactive_bank_with_balance(self):
        self.bank.is_active = False
        self.bank.save(update_fields=["is_active"])
        from core.models import FiscalYear

        fy = FiscalYear.objects.filter(company=self.company, end_date__year=self.today.year).first()
        if fy is None:
            self.skipTest("لا سنة مالية للسنة الحالية في الإعداد")
        kinds = {b["kind"] for b in pre_close_check(self.company, fy)}
        self.assertIn("bank_reconciliation", kinds)

    def test_fx_settlement_future_date_refused(self):
        with self.assertRaises(ValueError) as caught:
            settle_closed_fx_position(
                self.company,
                self.bank,
                reason="تسوية",
                as_of=self.today + datetime.timedelta(days=1),
            )
        self.assertIn("في المستقبل", str(caught.exception))

    def test_reversal_pair_inside_period_nets_in_reconciliation(self):
        # fix3-ب9: قيد وعكسه داخل شهر المطابقة وبلا بند كشف — يُقاصّان
        # فلا يبقيان بندين معلّقين يمنعان الإكمال.
        from accounting.services import post_journal, reverse_journal
        from reconciliation.services import compute_summary, create_reconciliation

        first = self.today.replace(day=1)
        entry = post_journal(
            company=self.company,
            entry_date=first,
            description="قيد اختبار عكس داخل الفترة",
            lines=[
                {"account": get_account(self.company, "1010"), "debit": Decimal("4000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "6000"), "debit": Decimal("0"), "credit": Decimal("4000")},
            ],
            created_by=self.user,
        )
        reverse_journal(entry, created_by=self.user, entry_date=self.today)
        recon = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=self.today.year,
            month=self.today.month,
            statement_balance=Decimal("50000"),
            created_by=self.user,
        )
        summary = compute_summary(recon)
        pair = [i for i in summary["book_items"] if abs(i["amount"]) == Decimal("4000")]
        self.assertEqual(len(pair), 2)
        self.assertTrue(all(i["matched"] and i["unmatched_amount"] == 0 for i in pair))
        self.assertEqual(summary["deposits_in_transit"], Decimal("0"))
        self.assertEqual(summary["outstanding_cheques"], Decimal("0"))
