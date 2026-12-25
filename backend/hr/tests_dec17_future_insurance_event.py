"""بند 4/6 — حدث تأميني بتاريخ مستقبلي لا يغيّر ملف الموظف اليوم.

إيقاف تأمين بعد ٦٠ يومًا كان يجعل is_insured=False اليوم، فيُحتسب مرتب
الشهر الحالي بلا تأمينات قبل أن يحل التاريخ. الحالة الحالية تتبع الأحداث
التي وقعت فعلًا؛ الحدث المستقبلي يُحفظ في السجل وينتظر تاريخه.
"""

import datetime
from decimal import Decimal

from core.clock import today as clock_today
from hr.models import EmployeeInsuranceEvent
from hr.services import record_insurance_event
from hr.tests import HrTestBase

SUSPEND = EmployeeInsuranceEvent.Action.SUSPEND
ENROLL = EmployeeInsuranceEvent.Action.ENROLL


class FutureInsuranceEventTests(HrTestBase):
    def _days(self, days):
        # ساعة الاختبار نفسها (HrTestBase يثبّت TEST_TODAY):
        # `timezone.localdate()` الحقيقي كان يقع قبل الساعة المثبتة
        # فيُحسب الحدث «المستقبلي» ماضيًا ويُطبَّق فورًا.
        return clock_today() + datetime.timedelta(days=days)

    def test_future_suspend_keeps_employee_insured_today(self):
        employee = self._employee(insured=True, insurance_wage="30000")
        record_insurance_event(employee, action=SUSPEND, event_date=self._days(60))
        employee.refresh_from_db()
        self.assertTrue(employee.is_insured)
        self.assertEqual(employee.insurance_wage, Decimal("30000.00"))
        self.assertEqual(employee.insurance_events.count(), 1)

    def test_future_enroll_does_not_insure_today(self):
        employee = self._employee(insured=False, insurance_wage="0")
        record_insurance_event(employee, action=ENROLL, event_date=self._days(45), insurance_wage=Decimal("20000"))
        employee.refresh_from_db()
        self.assertFalse(employee.is_insured)
        self.assertEqual(employee.insurance_wage, Decimal("0"))
        self.assertEqual(employee.insurance_events.count(), 1)

    def test_event_dated_today_still_applies(self):
        employee = self._employee(insured=True, insurance_wage="30000")
        record_insurance_event(employee, action=SUSPEND, event_date=clock_today())
        employee.refresh_from_db()
        self.assertFalse(employee.is_insured)

    def test_future_event_does_not_block_a_later_due_event(self):
        """حدث مستقبلي مسجَّل أولًا لا يمنع حدثًا حاليًا من التطبيق."""
        employee = self._employee(insured=True, insurance_wage="30000")
        record_insurance_event(employee, action=SUSPEND, event_date=self._days(60))
        record_insurance_event(employee, action=SUSPEND, event_date=self._days(-1))
        employee.refresh_from_db()
        self.assertFalse(employee.is_insured)
