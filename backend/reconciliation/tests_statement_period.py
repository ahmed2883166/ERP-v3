"""بند كشف خارج مدى المطابقة يُرفض، والحدود تُقبل (ب-٦: مدى متعدد الشهور)."""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from modules.tests import make_company
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount

from .models import StatementLine
from .services import add_statement_line, create_reconciliation


class StatementLinePeriodTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        roles = seed_default_roles(self.company)
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك الفترة",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        self.year, self.month = 2026, 3
        self.recon = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=self.year,
            month=self.month,
            statement_balance=Decimal("0"),
            created_by=self.user,
        )
        self.start = datetime.date(self.year, self.month, 1)
        last = calendar.monthrange(self.year, self.month)[1]
        self.end = datetime.date(self.year, self.month, last)

    def _add(self, day):
        return add_statement_line(
            recon=self.recon,
            line_date=day,
            description="بند كشف",
            amount=Decimal("100"),
            user=self.user,
        )

    def test_date_before_period_is_rejected(self):
        # ب-٦: أول مطابقة قد تغطي شهورًا سابقة بلا مطابقة (سنوية دفعة
        # واحدة)، فالرفض لما قبل آخر مطابقة مكتملة أو في شهر له مطابقته.
        from .services import complete_reconciliation

        february = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=2026,
            month=2,
            statement_balance=Decimal("0"),
            created_by=self.user,
        )
        complete_reconciliation(february, user=self.user)
        with self.assertRaises(ValueError) as ctx:
            self._add(self.start - datetime.timedelta(days=1))
        self.assertIn("خارج مدى المطابقة", str(ctx.exception))

    def test_date_after_period_is_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            self._add(self.end + datetime.timedelta(days=1))
        self.assertIn("خارج مدى المطابقة", str(ctx.exception))

    def test_boundary_dates_are_accepted(self):
        first = self._add(self.start)
        last = self._add(self.end)
        self.assertEqual(first.line_date, self.start)
        self.assertEqual(last.line_date, self.end)
        self.assertEqual(StatementLine.objects.filter(reconciliation=self.recon).count(), 2)
