"""بند ٥/٢ — حدث تأميني مستقبلي لا يُطبَّق أبدًا عند حلوله.

الحدث المستقبلي يُحفظ ولا يقلب حالة الموظف قبل تاريخه (وهذا صحيح)، لكنه
كان يبقى غير مطبَّق بعد حلول تاريخه أيضًا: «إيقاف» وقع يظل الموظف مؤمَّنًا،
و«تعديل أجر تأميني» وقع يظل الأجر القديم. الحالة تُعاد من السجل عند
الاستحقاق: احتساب المرتب يطبّق كل حدث مستحق حتى نهاية فترة الدورة.
"""

import datetime
from decimal import Decimal

from django.test import override_settings

from hr.models import EmployeeInsuranceEvent, PayrollCycle, PayrollResult
from hr.services import insurance_state_as_of, record_insurance_event, sync_insurance_state
from hr.tests import HrTestBase

ENROLL = EmployeeInsuranceEvent.Action.ENROLL
SUSPEND = EmployeeInsuranceEvent.Action.SUSPEND
WAGE_CHANGE = EmployeeInsuranceEvent.Action.WAGE_CHANGE


# ساعة مثبتة قبل يناير ٢٠٢٧: السيناريو كله «اليوم ديسمبر ٢٠٢٦ والحدث يستحق داخل
# دورة يناير». على الساعة الافتراضية (نهاية ٢٠٢٧) صار الحدث ماضيًا فطُبّق لحظة
# تسجيله، فسقط شرط «لم يحل بعد» — التثبيت يعيد للاختبار معناه لا يغيّر السلوك.
@override_settings(TEST_TODAY=datetime.date(2026, 12, 31))
class DueInsuranceEventTests(HrTestBase):
    def test_suspend_due_within_the_cycle_applies_at_calculation(self):
        employee = self._employee(insured=True, insurance_wage="30000")
        cycle_id = self._cycle()
        # إيقاف يستحق داخل فترة الدورة (يناير ٢٠٢٧) — اليوم ديسمبر ٢٠٢٦.
        record_insurance_event(employee, action=SUSPEND, event_date=datetime.date(2027, 1, 10))
        employee.refresh_from_db()
        self.assertTrue(employee.is_insured)  # لم يحل بعد

        self._run_cycle_to(cycle_id, "calculated")
        # الاحتساب يطبّق الحالة المؤرخة في الذاكرة فقط (إجازات-٤: الكتابة على
        # الملف كانت تفسد إعادة احتساب شهر قديم)، وتحديث الملف شغل أمر
        # apply_due_insurance_events. الدليل على التطبيق هو القسيمة نفسها.
        employee.refresh_from_db()
        self.assertTrue(employee.is_insured)
        # ولا استقطاع تأمينات للموظف في قسيمة الشهر.
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        self.assertFalse(result.lines.filter(code_snapshot="INS-EMP").exists())

    def test_wage_change_due_within_the_cycle_applies_at_calculation(self):
        employee = self._employee(insured=True, insurance_wage="30000")
        cycle_id = self._cycle()
        record_insurance_event(
            employee,
            action=WAGE_CHANGE,
            event_date=datetime.date(2027, 1, 5),
            insurance_wage=Decimal("20000"),
        )
        employee.refresh_from_db()
        self.assertEqual(employee.insurance_wage, Decimal("30000.00"))

        self._run_cycle_to(cycle_id, "calculated")
        # الملف لا يُكتب من الاحتساب (إجازات-٤)، والحالة المؤرخة تُقرأ من
        # السجل بتاريخ نهاية الفترة — وهي ما يحتسب به القسط.
        employee.refresh_from_db()
        self.assertTrue(employee.is_insured)
        self.assertEqual(employee.insurance_wage, Decimal("30000.00"))
        cycle = PayrollCycle.objects.get(pk=cycle_id)
        insured, wage, _event = insurance_state_as_of(employee, cycle.period_end)
        self.assertTrue(insured)
        self.assertEqual(wage, Decimal("20000.00"))

    def test_sync_is_idempotent_and_ignores_future_events(self):
        employee = self._employee(insured=True, insurance_wage="30000")
        record_insurance_event(employee, action=SUSPEND, event_date=datetime.date(2099, 1, 1))
        self.assertFalse(sync_insurance_state(employee, as_of=datetime.date(2026, 12, 31)))
        employee.refresh_from_db()
        self.assertTrue(employee.is_insured)

    def test_sync_applies_the_latest_due_event_only(self):
        employee = self._employee(insured=False, insurance_wage="0")
        record_insurance_event(
            employee, action=ENROLL, event_date=datetime.date(2026, 1, 1), insurance_wage=Decimal("25000")
        )
        record_insurance_event(employee, action=SUSPEND, event_date=datetime.date(2026, 6, 1))
        employee.refresh_from_db()
        self.assertFalse(employee.is_insured)  # الأحدث المستحق هو الإيقاف
        self.assertEqual(employee.insurance_wage, Decimal("25000.00"))
