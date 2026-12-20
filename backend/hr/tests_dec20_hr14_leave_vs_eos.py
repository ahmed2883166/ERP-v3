"""HR-14: «المتاح للاستخدام» ≠ «المستحق عند نهاية الخدمة» — والفرق مقصود.

سقف الترحيل سياسة **استخدام** (منع تكديس الإجازات)، وبدل نهاية الخدمة
يُدفع عن **الاستحقاق الكامل** المتراكم عبر سنوات الخدمة. الرقمان
يختلفان، والصح أن يُعرضا معًا لا أن يُوحَّدا في اتجاه يقتطع من الموظف.

هذا التست يثبت: (1) الرقمين مختلفان ومقصودان، (2) التسوية تدفع الكامل،
(3) الحقل الاختياري `cap_applies_to_settlement` يفعّل الخصم لمن يسمح
قانون بلده — وهو **مقفول افتراضيًا**.
"""

import datetime
from decimal import Decimal

from hr.models import LeaveRequest
from hr.services import eos_settlement_snapshot, leave_balance, leave_policy_for

from .tests import HrTestBase


class LeaveAvailableVsSettlementTests(HrTestBase):
    def setUp(self):
        super().setUp()
        # خدمة 4 سنوات كاملة من 2022، وإجازة 20 يومًا معتمدة في 2023.
        self.employee = self._employee(
            code="E-HR14", basic="30000", insured=False, insurance_wage="0", hire="2022-01-01"
        )
        policy = leave_policy_for(self.company)
        policy.carryover_max_days = Decimal("10")
        policy.carryover_start_year = 2022
        policy.save(update_fields=("carryover_max_days", "carryover_start_year"))
        LeaveRequest.objects.create(
            employee=self.employee,
            kind=LeaveRequest.Kind.ANNUAL,
            start_date=datetime.date(2023, 3, 1),
            end_date=datetime.date(2023, 3, 21),
            days=Decimal("20"),
            status=LeaveRequest.Status.APPROVED,
        )
        self.end_date = datetime.date(2026, 1, 1)

    def test_available_after_cap_is_less_than_full_accrual_and_both_are_reported(self):
        snapshot = eos_settlement_snapshot(self.employee, termination_date=self.end_date, reason="termination")
        paid = Decimal(str(snapshot["unused_leave_days"]))
        available = Decimal(str(snapshot["available_leave_days"]))
        # المتاح للاستخدام = استحقاق السنة (21) + المُرحَّل بسقف السياسة (10).
        self.assertEqual(available, Decimal("31.00"), "المتاح للاستخدام = الاستحقاق + المرحَّل المسقوف")
        self.assertGreater(paid, available, "المستحق عند نهاية الخدمة = الاستحقاق الكامل، أكبر من المسقوف")
        # البدل محسوب على الكامل لا على المسقوف.
        self.assertEqual(
            Decimal(str(snapshot["unused_leave_amount"])),
            (Decimal("30000") / Decimal("30") * paid).quantize(Decimal("0.01")),
        )

    def test_cap_does_not_touch_the_settlement_by_default(self):
        policy = leave_policy_for(self.company)
        self.assertFalse(policy.cap_applies_to_settlement, "الحقل لازم يكون مقفولًا افتراضيًا")
        snapshot = eos_settlement_snapshot(self.employee, termination_date=self.end_date, reason="termination")
        self.assertGreater(Decimal(str(snapshot["unused_leave_days"])), Decimal("31.00"))

    def test_optional_flag_applies_the_cap_when_the_client_enables_it(self):
        policy = leave_policy_for(self.company)
        policy.cap_applies_to_settlement = True
        policy.save(update_fields=("cap_applies_to_settlement",))
        snapshot = eos_settlement_snapshot(self.employee, termination_date=self.end_date, reason="termination")
        # الفلاج يقصّ المدفوع إلى المتاح للاستخدام (31) لا إلى سقف الترحيل (10).
        self.assertEqual(Decimal(str(snapshot["unused_leave_days"])), Decimal("31.00"))
        self.assertEqual(Decimal(str(snapshot["unused_leave_amount"])), Decimal("31000.00"))

    def test_balance_screen_reports_the_capped_available_number(self):
        balance = leave_balance(self.employee, 2026)["balances"]["annual"]
        self.assertEqual(Decimal(balance["carried_in"]), Decimal("10.00"))
