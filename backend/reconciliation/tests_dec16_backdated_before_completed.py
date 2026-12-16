"""بند ٨ (تقرير ١٦ ديسمبر): قيد مؤرخ قبل شهر مطابقة بنكية مكتملة.

المطابقة المكتملة لقطة على رصيد الدفتر آخر شهرها، وهو يجمع كل قيد
تاريخه ≤ نهاية الشهر. فقيد مؤرخ ١٥ يناير يُرحَّل بعد إكمال مطابقة
فبراير يغيّر لقطة فبراير المعتمدة، ولا يظهر في مطابقة مارس (لا معلّق
مرحّل من فبراير ولا حركة مارس). الحارس يمنع الترحيل قبل نهاية أي شهر
مطابقة مكتملة على أحد حسابات القيد أو داخله.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from core.services import create_fiscal_year
from reconciliation.models import BankReconciliation
from reconciliation.services import complete_reconciliation, create_reconciliation
from treasury.models import TreasuryAccount

from modules.tests import make_company


class BackdatedBeforeCompletedReconciliationTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        create_fiscal_year(self.company, 2026)
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك مطابقة",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        self.expense = get_account(self.company, "5000")
        self.recon = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=2026,
            month=3,
            statement_balance=Decimal("0"),
            created_by=self.user,
        )
        complete_reconciliation(self.recon, user=self.user)
        self.recon.refresh_from_db()
        self.assertEqual(self.recon.status, BankReconciliation.Status.COMPLETED)

    def _post(self, day):
        return post_journal(
            company=self.company,
            entry_date=day,
            description="قيد اختبار",
            lines=[
                {"account": self.expense, "debit": Decimal("500")},
                {"account": get_account(self.company, "1010"), "credit": Decimal("500")},
            ],
            confirm_negative_treasury=True,
        )

    def test_entry_dated_before_completed_month_is_refused(self):
        with self.assertRaisesMessage(ValueError, "مطابقة بنكية مكتملة"):
            self._post(datetime.date(2026, 1, 15))

    def test_entry_dated_after_completed_month_is_allowed(self):
        entry = self._post(datetime.date(2026, 4, 15))
        self.assertIsNotNone(entry.pk)
