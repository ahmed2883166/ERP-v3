"""HR-15: رفع الاستحقاق السنوي يطلع تحذيرًا في الشاشة لا يعدّي صامتًا.

الرصيد يُحسب من السياسة مباشرة (annual_entitlement_days)، فرفع الرقم يرفع
أرصدة كل الموظفين عن سنوات سابقة ويزيد بدل الإجازة في نهاية الخدمة.
"""

import datetime
from decimal import Decimal

from django.test import override_settings

from hr.services import leave_policy_for
from hr.tests import HrTestBase

URL = "/api/hr/leave-policy/"


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class LeaveEntitlementWarningTests(HrTestBase):
    def _put(self, **changes):
        resp = self.client.put(URL, changes, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_raising_annual_entitlement_returns_a_warning(self):
        policy = leave_policy_for(self.company)
        before = policy.annual_days
        data = self._put(annual_days=str(Decimal(before) + Decimal("5")))
        self.assertEqual(Decimal(data["annual_days"]), Decimal(before) + Decimal("5"))
        self.assertTrue(data["warnings"], "رفع الاستحقاق لازم يرجع تحذير")
        self.assertIn("الاستحقاق السنوي", data["warnings"][0])
        self.assertIn("نهاية الخدمة", data["warnings"][0])

    def test_raising_carryover_cap_also_warns(self):
        policy = leave_policy_for(self.company)
        old = policy.carryover_max_days or Decimal("0")
        data = self._put(carryover_max_days=str(Decimal(old) + Decimal("5")))
        self.assertTrue(data["warnings"], "رفع سقف الترحيل يوسّع الأرصدة كذلك")
        self.assertIn("سقف ترحيل", data["warnings"][0])

    def test_same_value_has_no_warning_and_lowering_warns(self):
        policy = leave_policy_for(self.company)
        data = self._put(annual_days=str(policy.annual_days))
        self.assertEqual(data["warnings"], [], "نفس القيمة مش تغيير")
        lowered = Decimal(policy.annual_days) - Decimal("2")
        data = self._put(annual_days=str(lowered))
        # السياسة صارت إصدارات: القراءة بالإصدار الساري، لا صف وحيد للشركة.
        self.assertEqual(leave_policy_for(self.company).annual_days, lowered)
        # إجازات-٣: التخفيض كان يمر صامتًا — صار له تحذير صريح لأنه
        # يقلّل الأرصدة وبدل نهاية الخدمة من تاريخ الإصدار.
        self.assertTrue(data["warnings"], "التخفيض لازم يرجع تحذير")
        self.assertTrue(any("خفّضت" in warning for warning in data["warnings"]), data["warnings"])
