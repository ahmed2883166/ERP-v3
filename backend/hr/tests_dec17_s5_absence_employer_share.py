"""بند ٥/٤ — غياب يحمّل الموظف جزءًا من حصة صاحب العمل.

غياب ١٠ أيام من ٣٠ كان يخفّض حصة صاحب العمل (18.75% × 10,000 = 1,875)
إلى المحمَّل فعليًا (1,250) ويُرحّل الفرق 625 مديونية على الموظف. حصة
صاحب العمل التزام عليه وحده (قانون التأمينات الاجتماعية ١٤٨/٢٠١٩)؛
الغياب يوقف أجر أيامه ولا ينقل عبء حصة صاحب العمل إلى الموظف.
ما يُحمَّل على الموظف يبقى نصيب أيام الإجازة بدون أجر وحدها.
"""

import datetime
from decimal import Decimal

from hr.models import AttendanceRecord, PayrollResult
from hr.tests import HrTestBase


class AbsenceEmployerShareTests(HrTestBase):
    def _absent(self, employee, start, end):
        day = start
        while day <= end:
            AttendanceRecord.objects.create(
                employee=employee,
                work_date=day,
                status=AttendanceRecord.Status.ABSENT,
                worked_hours=Decimal("0"),
            )
            day += datetime.timedelta(days=1)

    def test_absence_does_not_charge_the_employee_the_employer_share(self):
        employee = self._employee(insured=True, insurance_wage="10000", basic="10000")
        # غياب ١٠ أيام من ٣٠ — الحضور ٢٠ يومًا.
        self._absent(employee, datetime.date(2027, 1, 1), datetime.date(2027, 1, 10))
        day = datetime.date(2027, 1, 11)
        while day <= datetime.date(2027, 1, 31):
            AttendanceRecord.objects.create(employee=employee, work_date=day, status=AttendanceRecord.Status.PRESENT)
            day += datetime.timedelta(days=1)
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        # 18.75% × 10,000 = 1,875 على الشركة كاملة — لا يتحمل الموظف منها شيئًا.
        self.assertEqual(result.employer_share_total, Decimal("1875.00"))
        self.assertFalse(result.lines.filter(code_snapshot="INS-RECV").exists())
