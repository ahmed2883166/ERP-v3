"""دفعة إصلاح 3 — بنود HR المتوسطة (على 78617e94).

- سعودية-5: هدف مزامنة أجر التأمين = الأساسي + البدلات المستمرة.
- جديد-م3: سداد مستحق الجهة مخصص على دورة/شهر بسقف مستحق الدورة.
- إجازات-7: نسبة مرضية فوق 100٪ مرفوضة، وسنوات الإجازة الوسطى تُفحص.
- مصر-3/سعودية-3 (قص ثانٍ): كتلة الشهر الجزئي على الأساس المتناسب.
- إجازات-3: تخفيض الاستحقاق يرجع تحذيرًا (والشاشة تعرض التحذيرات).
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from accounting.services import get_account, post_journal
from hr.models import (
    EmployeeComponent,
    EmployeeInsuranceEvent,
    LeavePolicy,
    LeaveRequest,
    PayrollComponent,
    PayrollCycle,
    PayrollResult,
)
from hr.serializers import LeavePolicySerializer
from hr.services import (
    _leave_working_days,
    calculate_payroll_cycle,
    leave_policy_for,
    settle_entity_liability,
    sync_insurance_wage_with_basic,
)
from hr.tests import HrTestBase
from hr.views import _assert_leave_balance


class InsuranceSyncTargetTests(HrTestBase):
    def test_sync_target_includes_continuous_allowances(self):
        employee = self._employee(code="E-SYNC", basic="10000", insured=True, insurance_wage="10000")
        company = employee.company
        company.insurance_wage_policy = "auto"
        company.insurance_review_month = 7
        company.save(update_fields=["insurance_wage_policy", "insurance_review_month"])
        housing = PayrollComponent.objects.create(
            company=company,
            code="HOUSING-F3",
            name_ar="بدل سكن",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("2000"),
        )
        EmployeeComponent.objects.create(
            employee=employee,
            component=housing,
            value=Decimal("2000"),
            effective_from=employee.hire_date,
            is_active=True,
        )
        self.assertTrue(sync_insurance_wage_with_basic(employee, effective_date=datetime.date(2027, 7, 1)))
        event = employee.insurance_events.filter(action=EmployeeInsuranceEvent.Action.WAGE_CHANGE).first()
        self.assertIsNotNone(event)
        # الأساسي 10,000 + سكن 2,000 — لا الأساسي وحده.
        self.assertEqual(Decimal(str(event.insurance_wage_snapshot)), Decimal("12000.00"))


class EntitySettlementCycleAllocationTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self._fund("100000")
        # مستحق تأمينات دورة يناير 2027 = 2,000 في قيد ترحيلها،
        # ومستحق آخر غير مخصص 2,000 — الإجمالي 4,000.
        journal = post_journal(
            company=self.company,
            entry_date=datetime.date(2027, 1, 31),
            description="ترحيل مرتبات يناير",
            lines=[
                {"account": get_account(self.company, "6200"), "debit": Decimal("2000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2210"), "debit": Decimal("0"), "credit": Decimal("2000")},
            ],
            created_by=self.user,
        )
        post_journal(
            company=self.company,
            entry_date=datetime.date(2027, 1, 31),
            description="مستحق تأمينات غير مخصص",
            lines=[
                {"account": get_account(self.company, "6200"), "debit": Decimal("2000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2210"), "debit": Decimal("0"), "credit": Decimal("2000")},
            ],
            created_by=self.user,
        )
        self.cycle = PayrollCycle.objects.create(
            company=self.company,
            period_start=datetime.date(2027, 1, 1),
            period_end=datetime.date(2027, 1, 31),
            payment_date=datetime.date(2027, 2, 5),
            status=PayrollCycle.Status.POSTED,
            rule_set=self.ruleset,
            journal_entry=journal,
        )

    def _settle(self, amount, cycle="__cycle__"):
        return settle_entity_liability(
            company=self.company,
            treasury_account=self.cash,
            liability="insurance",
            amount=Decimal(amount),
            settlement_date=datetime.date(2027, 2, 15),
            created_by=self.user,
            cycle=self.cycle if cycle == "__cycle__" else cycle,
        )

    def test_allocation_above_cycle_due_refused_despite_total(self):
        with self.assertRaisesMessage(ValidationError, "المتبقي من مستحق"):
            self._settle("2500")

    def test_allocation_saved_on_cycle_and_capped_by_it(self):
        settlement = self._settle("2000")
        self.assertEqual(settlement.cycle_id, self.cycle.pk)
        # شهر يناير سُدّد كاملًا مخصصًا: أي سداد آخر عليه مرفوض ولو
        # بقي 2,000 غير مخصصة في الإجمالي.
        with self.assertRaisesMessage(ValidationError, "المتبقي من مستحق"):
            self._settle("1")
        # والسداد بلا تخصيص على الإجمالي ما زال يعمل.
        unallocated = self._settle("2000", cycle=None)
        self.assertIsNone(unallocated.cycle_id)


class SickRateAndMiddleYearTests(HrTestBase):
    def test_sick_rate_above_100_refused_by_serializer_and_model(self):
        policy = LeavePolicy.objects.filter(company=self.company).first()
        serializer = LeavePolicySerializer(policy, data={"sick_first_rate": "150"}, partial=True)
        self.assertFalse(serializer.is_valid())
        self.assertIn("sick_first_rate", serializer.errors)

        bad = LeavePolicy(
            company=self.company,
            effective_from=datetime.date(2027, 6, 1),
            sick_second_rate=Decimal("150"),
        )
        with self.assertRaises(ValidationError):
            bad.full_clean()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                bad.save()

    def test_middle_year_of_long_leave_is_checked(self):
        employee = self._employee(code="E-LEAVE", basic="10000", hire="2025-01-01")
        start = datetime.date(2025, 12, 29)
        end = datetime.date(2027, 1, 5)
        leave = LeaveRequest.objects.create(
            employee=employee,
            kind=LeaveRequest.Kind.ANNUAL,
            start_date=start,
            end_date=end,
            days=Decimal(_leave_working_days(employee, start, end)),
        )
        # نصيبا 2025 و2027 صغيران، ونصيب 2026 الوسطى سنة كاملة فوق
        # الرصيد — كان يمرّ لأن الفحص على سنتي الطرفين فقط.
        with self.assertRaisesMessage(Exception, "2026"):
            _assert_leave_balance(leave)


class PartialMonthInsuranceClampTests(HrTestBase):
    def test_mid_month_hire_unpaid_leave_shares_on_prorated_base(self):
        # تعيين 16 أبريل بأجر تأمين 2,700 (الحد الأدنى): أساس الفترة
        # المتناسب 1,350. إجازة بدون أجر 19–23 أبريل (4 أيام عمل من
        # 12 يوم عمل في فترة الخدمة) تحمّل الموظف ثلث حصة صاحب العمل.
        employee = self._employee(code="E-PART", basic="2700", insured=True, insurance_wage="2700", hire="2027-04-16")
        LeaveRequest.objects.create(
            employee=employee,
            kind=LeaveRequest.Kind.UNPAID,
            start_date=datetime.date(2027, 4, 19),
            end_date=datetime.date(2027, 4, 23),
            days=Decimal("4"),
            status=LeaveRequest.Status.APPROVED,
        )
        cycle_id = self._cycle(period=(datetime.date(2027, 4, 1), datetime.date(2027, 4, 30)), payment="2027-05-05")
        calculate_payroll_cycle(cycle_id, actor=self.user)
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        amounts = {line.code_snapshot: line.amount for line in result.lines.all()}
        # 11٪ × 1,350 وحصة صاحب عمل 18.75٪ × 1,350 = 253.13 لا 506.25
        # (شهر كامل)؛ المحمَّل على الموظف ثلثها والباقي على الشركة.
        self.assertEqual(amounts.get("INS-EMP"), Decimal("148.50"), amounts)
        self.assertEqual(amounts.get("INS-RECV"), Decimal("84.38"), amounts)
        self.assertEqual(amounts.get("INS-EMPR"), Decimal("168.75"), amounts)


class LeavePolicyDecreaseWarningTests(HrTestBase):
    def test_lowering_entitlement_returns_warning(self):
        # leave_policy_for ينشئ السياسة الافتراضية إن غابت (قاعدة الاختبار
        # لا تزرع سياسة) — الاستعلام المباشر كان يرجع None فينهار الاختبار.
        policy = leave_policy_for(self.company)
        resp = self.client.put(
            "/api/hr/leave-policy/",
            {"annual_days": str(Decimal(policy.annual_days) - Decimal("2"))},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["warnings"], "تخفيض الاستحقاق لازم يرجع تحذير")
        self.assertIn("خفّضت", resp.data["warnings"][0])
