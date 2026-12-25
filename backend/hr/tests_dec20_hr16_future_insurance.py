"""HR-16 (تست حماية): حدث تأمين مستقبلي لا يصفّر تأمين الشهر الحالي.

الحدث المسجَّل بتاريخ مستقبلي (إنهاء/إيقاف بعد أسبوعين) يُحفظ في السجل
**ولا يقلب ملف الموظف اليوم**، وإلا حُسب مرتب الشهر الحالي بلا تأمينات
قبل أن يحل التاريخ. وحساب الشهر يأخذ الأجر الساري عند بداية الفترة من
الحدث السابق، لا أجر اليوم.

يُثبت فشل التست بإزالة شرط `event_date > today` من
`record_insurance_event` (وقتها يصير الموظف غير مؤمَّن فورًا والأساس صفر).
"""

import datetime
from decimal import Decimal

from hr.models import EmployeeInsuranceEvent
from hr.services import insurance_base_for_period, record_insurance_event

from .tests import HrTestBase

# ساعة HrTestBase مثبّتة على نهاية 2027، فالمستقبل يبدأ من 2028.
FEB_2028 = (datetime.date(2028, 2, 1), datetime.date(2028, 2, 29))


class FutureInsuranceEventTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(
            code="E-HR16", basic="10000", insured=True, insurance_wage="10000", hire="2026-01-01"
        )

    def test_future_termination_does_not_zero_this_month(self):
        record_insurance_event(
            self.employee,
            action=EmployeeInsuranceEvent.Action.TERMINATE,
            event_date=datetime.date(2028, 2, 15),
            insurance_wage=Decimal("10000"),
        )
        self.employee.refresh_from_db()
        # الحالة الحالية ما اتقلبتش: الموظف لسه مؤمَّن قبل تاريخ الإنهاء.
        self.assertTrue(self.employee.is_insured, "حدث مستقبلي قلب حالة التأمين اليوم")
        self.assertEqual(Decimal(str(self.employee.insurance_wage)), Decimal("10000.00"))
        # الشهر السابق للحدث أساسه كامل (10,000) — الحدث المستقبلي ما لمسهوش.
        jan = (datetime.date(2028, 1, 1), datetime.date(2028, 1, 31))
        self.assertEqual(
            insurance_base_for_period(self.employee, *jan),
            Decimal("10000.0000"),
            "أساس تأمين الشهر الحالي اتصفّر بحدث مستقبلي",
        )
        # وشهر الحدث نفسه مقسوم باليوم لا صفرًا: 14 يومًا × 10,000 ÷ 29.
        self.assertEqual(insurance_base_for_period(self.employee, *FEB_2028), Decimal("4827.5862"))

    def test_past_event_still_applies(self):
        record_insurance_event(
            self.employee,
            action=EmployeeInsuranceEvent.Action.SUSPEND,
            event_date=datetime.date(2026, 1, 1),
            insurance_wage=Decimal("10000"),
        )
        self.employee.refresh_from_db()
        self.assertFalse(self.employee.is_insured, "الحدث الماضي لازم يطبّق فورًا")
