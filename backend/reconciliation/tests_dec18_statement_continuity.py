"""LM-004: استمرارية رصيد الكشف البنكي.

رصيد الكشف ليس رقمًا حرًّا: رصيد المطابقة السابقة + بنود هذا الشهر =
رصيده. الفرق صفر في المطابقة لا يعني أن رقم البنك صحيح.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from reconciliation.models import BankReconciliation, StatementLine
from reconciliation.services import statement_continuity
from retail.tests import make_company

from treasury.models import TreasuryAccount


class StatementContinuityTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )

    def _recon(self, year, month, balance, status=BankReconciliation.Status.DRAFT):
        return BankReconciliation.objects.create(
            company=self.company,
            treasury_account=self.bank,
            year=year,
            month=month,
            statement_balance=Decimal(balance),
            status=status,
        )

    def test_first_reconciliation_has_no_reference(self):
        recon = self._recon(2026, 1, "1000")
        self.assertIsNone(statement_continuity(recon))

    def test_matching_balance_passes(self):
        self._recon(2026, 1, "1000", status=BankReconciliation.Status.COMPLETED)
        feb = self._recon(2026, 2, "1200")
        StatementLine.objects.create(
            reconciliation=feb, line_date=datetime.date(2026, 2, 10), amount=Decimal("200"), description="إيداع"
        )
        chain = statement_continuity(feb)
        self.assertTrue(chain["ok"], chain)
        self.assertEqual(Decimal(chain["expected_balance"]), Decimal("1200"))

    def test_broken_balance_detected(self):
        self._recon(2026, 1, "1000", status=BankReconciliation.Status.COMPLETED)
        feb = self._recon(2026, 2, "1300")
        StatementLine.objects.create(
            reconciliation=feb, line_date=datetime.date(2026, 2, 10), amount=Decimal("200"), description="إيداع"
        )
        chain = statement_continuity(feb)
        self.assertFalse(chain["ok"], chain)
        self.assertEqual(Decimal(chain["expected_balance"]), Decimal("1200"))
        self.assertEqual(Decimal(chain["statement_balance"]), Decimal("1300"))
