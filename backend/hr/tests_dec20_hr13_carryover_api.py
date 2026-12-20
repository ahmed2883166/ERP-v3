"""HR-13: ترحيل الإجازة كان مستحيل التفعيل من الـAPI.

الحقلان `carryover_max_days` و`carryover_start_year` موجودان في النموذج
وخدمة الرصيد وتستاتها، لكنهما غائبان عن `LeavePolicySerializer` — فأي
محاولة لتفعيل الترحيل من الشاشة كانت تُرفض كحقل غير معروف، والافتراضي
(صفر) يبقى ساريًا فتبقى الميزة ميتة.
"""

import datetime
from decimal import Decimal

from hr.models import LeaveRequest
from hr.services import leave_balance, leave_policy_for

from .tests import HrTestBase

POLICY_URL = "/api/hr/leave-policy/"


class LeaveCarryoverApiTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(
            code="E-CRY2", basic="9000", insured=False, insurance_wage="0", hire="2025-01-01"
        )

    def test_policy_endpoint_exposes_carryover_fields(self):
        resp = self.client.get(POLICY_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("carryover_max_days", resp.data)
        self.assertIn("carryover_start_year", resp.data)

    def test_enabling_carryover_through_the_api_takes_effect(self):
        year = datetime.date.today().year
        resp = self.client.put(
            POLICY_URL,
            {"carryover_max_days": "10", "carryover_start_year": year},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        policy = leave_policy_for(self.company)
        self.assertEqual(Decimal(str(policy.carryover_max_days)), Decimal("10.00"))
        self.assertEqual(policy.carryover_start_year, year)
        # الترحيل بقى يعمل فعلًا: 5 أيام مستهلكة من 21 تترك 16، بسقف 10.
        LeaveRequest.objects.create(
            employee=self.employee,
            kind=LeaveRequest.Kind.ANNUAL,
            start_date=datetime.date(year, 3, 2),
            end_date=datetime.date(year, 3, 9),
            days=Decimal("5"),
            status=LeaveRequest.Status.APPROVED,
        )
        balance = leave_balance(self.employee, year + 1)["balances"]["annual"]
        self.assertEqual(Decimal(balance["carried_in"]), Decimal("10.00"))

    def test_negative_cap_is_refused(self):
        resp = self.client.put(POLICY_URL, {"carryover_max_days": "-1"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_implausible_start_year_is_refused(self):
        resp = self.client.put(POLICY_URL, {"carryover_start_year": 1900}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
