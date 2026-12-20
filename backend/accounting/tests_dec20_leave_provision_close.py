"""مانع إقفال: مخصص الإجازات غير المرحَّل حتى نهاية السنة.

سنة تُقفل والمخصص غير مرحَّل تظهر بربح أعلى من حقيقته. نفس نمط
due_depreciation: حركة صريحة، مانع عند الإقفال، وتجاوز صريح مسجَّل.
"""

import datetime


from django.test import override_settings

from accounting.closing import close_fiscal_year, pre_close_check
from audit.models import AuditLog
from core.services import create_fiscal_year
from hr.services import post_leave_provision
from hr.tests import HrTestBase


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class LeaveProvisionClosingTests(HrTestBase):
    def _fiscal_year(self):
        return create_fiscal_year(self.company, 2026)

    def _kinds(self, fy):
        return {blocker["kind"]: blocker for blocker in pre_close_check(self.company, fy)}

    def test_unposted_provision_blocks_closing(self):
        self._employee(code="E800", hire="2026-01-01")
        fy = self._fiscal_year()
        blockers = self._kinds(fy)
        self.assertIn("leave_provision_due", blockers)
        self.assertEqual(blockers["leave_provision_due"]["count"], 1)
        with self.assertRaises(ValueError) as ctx:
            close_fiscal_year(self.company, fy, user=self.user)
        self.assertIn("مخصص إجازات", str(ctx.exception))

    def test_posted_provision_clears_the_blocker(self):
        self._employee(code="E801", hire="2026-01-01")
        fy = self._fiscal_year()
        post_leave_provision(self.company, as_of=fy.end_date, actor=self.user)
        self.assertNotIn("leave_provision_due", self._kinds(fy))

    def test_explicit_override_is_audited(self):
        self._employee(code="E802", hire="2026-01-01")
        fy = self._fiscal_year()
        months = [f"2026-{month:02d}" for month in range(1, 13)]
        closed, _entry = close_fiscal_year(
            self.company,
            fy,
            user=self.user,
            confirm_no_payroll_months=months,
            confirm_leave_provision_unposted=True,
        )
        self.assertTrue(closed.is_closed)
        audit = AuditLog.objects.get(company=self.company, action="confirm_leave_provision_unposted")
        self.assertEqual(audit.user_id, self.user.pk)
        self.assertEqual(audit.details["fiscal_year"], fy.name)

    def test_posting_again_on_the_same_date_creates_no_second_entry(self):
        self._employee(code="E803", hire="2026-01-01")
        fy = self._fiscal_year()
        first = post_leave_provision(self.company, as_of=fy.end_date, actor=self.user)
        second = post_leave_provision(self.company, as_of=fy.end_date, actor=self.user)
        self.assertIsNotNone(first["entry_id"])
        self.assertIsNone(second["entry_id"], second)
        self.assertNotIn("leave_provision_due", self._kinds(fy))
