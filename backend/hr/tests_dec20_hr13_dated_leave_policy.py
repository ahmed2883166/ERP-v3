"""بند HR عالي ١٣ — سياسة الإجازات إصدارات مؤرخة.

قبل: صف واحد لكل شركة، فرفع الاستحقاق ٢١→٣٠ كان يعيد حساب السنوات
الماضية بالرقم الجديد (مرحّل ٨٠ ← ١٢٥) ويغيّر بدل نهاية الخدمة عن ماضٍ
لم تكن فيه القاعدة.

بعد: كل تعديل إصدار بتاريخ سريان، والحساب يقرأ الإصدار الساري في التاريخ.
"""

import datetime
from decimal import Decimal

from hr.models import LeavePolicy
from hr.services import accumulated_annual_leave, leave_balance, leave_policy_for
from hr.tests import HrTestBase

POLICY_URL = "/api/hr/leave-policy/"


class DatedLeavePolicyTests(HrTestBase):
    def _employee(self, code="E13", basic="30000", hire="2020-01-01"):
        return super()._employee(code=code, basic=basic, hire=hire)

    def _policy(self):
        return leave_policy_for(self.company)

    def _add_version(self, effective_from, annual_days):
        return LeavePolicy.objects.create(
            company=self.company,
            effective_from=effective_from,
            annual_days=Decimal(str(annual_days)),
            sick_days=self._policy().sick_days,
            emergency_days=self._policy().emergency_days,
        )

    def test_a_single_version_keeps_the_numbers_identical(self):
        employee = self._employee()
        policy = self._policy()
        self.assertEqual(policy.annual_days, Decimal("21"))
        balance = leave_balance(employee, 2027)
        self.assertEqual(balance["balances"]["annual"]["entitlement"], "21.00")
        before = accumulated_annual_leave(employee, end_date=datetime.date(2027, 3, 1))
        # إصدار جديد بنفس الأرقام لا يغيّر رقمًا واحدًا.
        self._add_version(datetime.date(2027, 6, 1), "21")
        self.assertEqual(accumulated_annual_leave(employee, end_date=datetime.date(2027, 3, 1)), before)

    def test_a_raise_does_not_rewrite_past_accrual(self):
        employee = self._employee()
        before = accumulated_annual_leave(employee, end_date=datetime.date(2027, 3, 1))
        self._add_version(datetime.date(2027, 6, 1), "30")
        # الماضي (قبل تاريخ الإصدار) لا يتغيّر إطلاقًا — العيب كان ٨٠ ← ١٢٥.
        self.assertEqual(accumulated_annual_leave(employee, end_date=datetime.date(2027, 3, 1)), before)

    def test_the_raise_applies_from_its_own_date_forward(self):
        employee = self._employee()
        before = accumulated_annual_leave(employee, end_date=datetime.date(2027, 12, 31))
        self._add_version(datetime.date(2027, 6, 1), "30")
        after = accumulated_annual_leave(employee, end_date=datetime.date(2027, 12, 31))
        self.assertGreater(after, before)
        # الزيادة تخص نصف السنة الأخيرة فقط (٢١٤ يومًا من ٣٦٥ × ٩ أيام).
        self.assertLess(after - before, Decimal("10"))

    def test_the_api_creates_a_new_version_and_keeps_the_old_one(self):
        policy = self._policy()
        old_pk = policy.pk
        response = self.client.put(POLICY_URL, {"annual_days": "30"}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(str(response.data["annual_days"]), "30.00")
        old = LeavePolicy.objects.get(pk=old_pk)
        self.assertEqual(old.annual_days, Decimal("21"))
        self.assertEqual(LeavePolicy.objects.filter(company=self.company).count(), 2)
        self.assertEqual(response.data["effective_from"], str(response.data["effective_from"]))
        self.assertTrue(any("يسري الإصدار الجديد" in item for item in response.data["warnings"]))

    def test_a_second_edit_the_same_day_updates_todays_version(self):
        self.client.put(POLICY_URL, {"annual_days": "30"}, format="json")
        self.client.put(POLICY_URL, {"annual_days": "28"}, format="json")
        versions = LeavePolicy.objects.filter(company=self.company).order_by("effective_from")
        self.assertEqual(versions.count(), 2)
        self.assertEqual(versions.last().annual_days, Decimal("28"))

    def test_the_policy_read_for_a_date_is_the_version_in_force(self):
        self._add_version(datetime.date(2027, 6, 1), "30")
        self.assertEqual(leave_policy_for(self.company, on_date=datetime.date(2027, 3, 1)).annual_days, Decimal("21"))
        self.assertEqual(leave_policy_for(self.company, on_date=datetime.date(2027, 7, 1)).annual_days, Decimal("30"))
