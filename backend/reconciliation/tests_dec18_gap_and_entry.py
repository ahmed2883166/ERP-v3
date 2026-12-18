"""LM-004/L-033: فجوة الشهر، اعتماد رصيد البداية، وإنشاء قيد من بند الكشف."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from reconciliation.models import BankReconciliation, StatementLine
from reconciliation.services import (
    complete_reconciliation,
    create_entry_from_statement_line,
    create_reconciliation,
    statement_continuity,
)
from retail.tests import make_company
from treasury.models import TreasuryAccount


class ReconciliationGapTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )

    def _recon(self, year, month, balance, status=BankReconciliation.Status.DRAFT, opening=None):
        return BankReconciliation.objects.create(
            company=self.company,
            treasury_account=self.bank,
            year=year,
            month=month,
            statement_balance=Decimal(balance),
            opening_statement_balance=None if opening is None else Decimal(opening),
            status=status,
        )

    def test_gap_message_names_missing_month(self):
        self._recon(2026, 1, "1000", status=BankReconciliation.Status.COMPLETED)
        march = self._recon(2026, 3, "0")
        chain = statement_continuity(march)
        self.assertTrue(chain["gap"])
        self.assertEqual(chain["expected_month"], "2026-02")
        # الرسالة تستخدم مفاتيح موجودة في الإرجاع — لا KeyError.
        with self.assertRaisesMessage(ValueError, "2026-02"):
            complete_reconciliation(march, user=self.admin)

    def test_confirm_gap_allows_historical_company(self):
        self._recon(2026, 1, "1000", status=BankReconciliation.Status.COMPLETED)
        march = self._recon(2026, 3, "0")
        # بلا تجاوز: رفض. (لا بنود ولا فرق، فالرفض من الفجوة وحدها.)
        with self.assertRaisesMessage(ValueError, "2026-02"):
            complete_reconciliation(march, user=self.admin)
        # مع التجاوز الصريح يمضي (المطابقة بلا بنود ولا فرق).
        recon = complete_reconciliation(march, user=self.admin, confirm_gap=True)
        self.assertEqual(recon.status, BankReconciliation.Status.COMPLETED)

    def test_accepted_opening_balance_replaces_reference(self):
        march = self._recon(2026, 3, "1200", opening="1000")
        StatementLine.objects.create(
            reconciliation=march,
            line_date=datetime.date(2026, 3, 5),
            amount=Decimal("200"),
            description="إيداع",
        )
        chain = statement_continuity(march)
        self.assertFalse(chain["gap"])
        self.assertTrue(chain["ok"], chain)
        self.assertEqual(Decimal(chain["expected_balance"]), Decimal("1200"))

    def test_create_refuses_missing_previous_month_without_opening(self):
        self._recon(2026, 1, "1000", status=BankReconciliation.Status.COMPLETED)
        with self.assertRaisesMessage(ValueError, "2026-02"):
            create_reconciliation(
                company=self.company,
                treasury_account=self.bank,
                year=2026,
                month=3,
                statement_balance="1000",
                created_by=self.admin,
            )
        # مع رصيد بداية معتمد تُقبل.
        recon = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=2026,
            month=3,
            statement_balance="1000",
            opening_statement_balance="1000",
            created_by=self.admin,
        )
        self.assertEqual(recon.opening_statement_balance, Decimal("1000"))


class StatementLineEntryTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        self.recon = BankReconciliation.objects.create(
            company=self.company,
            treasury_account=self.bank,
            year=2026,
            month=3,
            statement_balance=Decimal("-50"),
            opening_statement_balance=Decimal("0"),
        )
        self.fees = get_account(self.company, "5790")
        from treasury.services import post_treasury_transaction

        post_treasury_transaction(
            company=self.company,
            treasury_account=self.bank,
            kind="RECEIPT",
            amount=Decimal("1000"),
            transaction_date=datetime.date(2026, 3, 1),
            description="تمويل",
        )

    def _line(self, day, amount="-50"):
        return StatementLine.objects.create(
            reconciliation=self.recon,
            line_date=day,
            amount=Decimal(amount),
            description="رسوم بنكية",
        )

    def test_entry_created_and_matched(self):
        line = self._line(datetime.date(2026, 3, 10))
        entry = create_entry_from_statement_line(
            recon=self.recon,
            line=line,
            counterpart_account=self.fees,
            user=self.admin,
        )
        line.refresh_from_db()
        self.assertEqual(line.matched_entry_id, entry.pk)
        self.assertEqual(entry.entry_date, datetime.date(2026, 3, 10))

    def test_line_outside_period_refused(self):
        line = self._line(datetime.date(2026, 4, 2))
        with self.assertRaisesMessage(ValueError, "خارج فترة المطابقة"):
            create_entry_from_statement_line(
                recon=self.recon,
                line=line,
                counterpart_account=self.fees,
                user=self.admin,
            )
