"""بند 17: الحدث التأميني المسجَّل متأخرًا بتاريخ سابق لا يغيّر الحالة
الحالية متجاهلًا أحداثًا أحدث منه؛ يُحفظ تاريخيًا فقط."""

import datetime
from decimal import Decimal

from hr.models import EmployeeInsuranceEvent
from hr.services import record_insurance_event
from hr.tests import HrTestBase

# تواريخ ماضية: الحدث المستقبلي لا يغيّر الحالة اليوم (بند 4/6) — والاختبار
# هنا عن ترتيب الأحداث وحدها.
JAN = datetime.date(2025, 1, 1)
JUN = datetime.date(2025, 6, 1)
JUL = datetime.date(2025, 7, 1)


class BackdatedInsuranceEventTests(HrTestBase):
    def test_late_old_enroll_does_not_undo_later_terminate(self):
        emp = self._employee(insured=True, insurance_wage="30000")
        record_insurance_event(emp, action=EmployeeInsuranceEvent.Action.TERMINATE, event_date=JUN)
        emp.refresh_from_db()
        self.assertFalse(emp.is_insured)

        record_insurance_event(
            emp,
            action=EmployeeInsuranceEvent.Action.ENROLL,
            event_date=JAN,
            insurance_wage=Decimal("20000"),
        )
        emp.refresh_from_db()
        # الحالة الحالية تتبع حدث يونيو الأحدث، لا الإدخال المتأخر.
        self.assertFalse(emp.is_insured)
        self.assertEqual(emp.insurance_wage, Decimal("30000.00"))
        # الحدث القديم محفوظ في السجل التاريخي.
        self.assertEqual(emp.insurance_events.count(), 2)

    def test_late_old_wage_change_does_not_overwrite_current_wage(self):
        emp = self._employee(insured=True, insurance_wage="30000")
        record_insurance_event(
            emp,
            action=EmployeeInsuranceEvent.Action.WAGE_CHANGE,
            event_date=JUN,
            insurance_wage=Decimal("40000"),
        )
        record_insurance_event(
            emp,
            action=EmployeeInsuranceEvent.Action.WAGE_CHANGE,
            event_date=JAN,
            insurance_wage=Decimal("20000"),
        )
        emp.refresh_from_db()
        self.assertTrue(emp.is_insured)
        self.assertEqual(emp.insurance_wage, Decimal("40000.00"))

    def test_chronological_events_still_apply(self):
        emp = self._employee(insured=False, insurance_wage="0")
        record_insurance_event(
            emp,
            action=EmployeeInsuranceEvent.Action.ENROLL,
            event_date=JAN,
            insurance_wage=Decimal("20000"),
        )
        record_insurance_event(emp, action=EmployeeInsuranceEvent.Action.TERMINATE, event_date=JUN)
        emp.refresh_from_db()
        self.assertFalse(emp.is_insured)
        record_insurance_event(
            emp,
            action=EmployeeInsuranceEvent.Action.RESUME,
            event_date=JUL,
            insurance_wage=Decimal("45000"),
        )
        emp.refresh_from_db()
        self.assertTrue(emp.is_insured)
        self.assertEqual(emp.insurance_wage, Decimal("45000.00"))
