"""تغطية إقفال السنة مع حالات المستخلصات والمحجوزات (بلا تغيير سلوك).

- مستخلص APPROVED محصّل جزئيًا لا يمنع الإقفال، والذمة تبقى قائمة.
- مستخلص APPROVED عليه إفراج محجوز لا يمنع الإقفال.
- مستخلص معكوس (مرتجع) لا يمنع الإقفال، ومحجوزه يعود إلى 2300 صفرًا.
"""

import datetime
from decimal import Decimal

from accounting.closing import close_fiscal_year, pre_close_check
from accounting.services import effective_journal_lines
from contracting.models import ProgressBilling
from contracting.services import (
    collect_billing,
    release_retention,
    reverse_billing,
)
from contracting.tests_con1_fixes import ContractingCon1Tests

D = Decimal
YEAR = 2026


class ClosingCoverageTests(ContractingCon1Tests):
    def gl(self, code):
        rows = effective_journal_lines(self.company).filter(account__code=code)
        return sum((r.debit - r.credit for r in rows), D("0"))

    def _kinds(self):
        return {b["kind"] for b in pre_close_check(self.company, self.fy)}

    def test_partially_collected_approved_billing_does_not_block_close(self):
        billing = self._billing(qty="100", tax_rate="0")  # 100,000، محجوز 5%، صافي 95,000
        collect_billing(
            company=self.company,
            branch=self.branch,
            billing=billing,
            treasury_account=self.cash,
            collection_date=datetime.date(YEAR, 7, 1),
            amount=D("40000"),
            user=self.user,
        )
        billing.refresh_from_db()
        self.assertEqual(billing.status, ProgressBilling.Status.APPROVED)
        self.assertNotIn("progress_billings", self._kinds())
        close_fiscal_year(self.company, self.fy, user=self.user)
        self.fy.refresh_from_db()
        self.assertTrue(self.fy.is_closed)
        # الذمة المتبقية قائمة بعد الإقفال (تحصيل 40,000 من 95,000 صافي)
        self.assertEqual(self.gl("1100"), D("55000"))

    def test_billing_with_released_retention_does_not_block_close(self):
        billing = self._billing(qty="100", tax_rate="0")  # محجوز 5,000
        release_retention(
            billing.pk, D("5000"), company=self.company, release_date=datetime.date(YEAR, 9, 1), actor=self.approver
        )
        self.assertNotIn("progress_billings", self._kinds())
        close_fiscal_year(self.company, self.fy, user=self.user)
        self.fy.refresh_from_db()
        self.assertTrue(self.fy.is_closed)

    def test_reversed_billing_does_not_block_close_and_keeps_retention_clean(self):
        billing = self._billing(qty="100", tax_rate="0")
        self.assertEqual(self.gl("4300"), D("-100000"))
        reverse_billing(billing.pk, company=self.company, actor=self.approver)
        billing.refresh_from_db()
        self.assertEqual(billing.status, ProgressBilling.Status.REVERSED)
        self.assertEqual(self.gl("4300"), D("0"))
        self.assertEqual(self.gl("2300"), D("0"))
        self.assertNotIn("progress_billings", self._kinds())
        close_fiscal_year(self.company, self.fy, user=self.user)
        self.fy.refresh_from_db()
        self.assertTrue(self.fy.is_closed)
