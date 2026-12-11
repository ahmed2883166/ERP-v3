import datetime
from decimal import Decimal

from django.utils import timezone

from hr.models import (
    BonusLine,
    BonusRun,
    EmployeeContract,
    EmployeeLoan,
    LeaveRequest,
    PayrollComponent,
    PayrollCycle,
    PayrollResult,
)
from hr.services import create_eos_settlement, employee_annual_ledger, leave_balance
from hr.tests import HrTestBase


class HrReviewFixesTests(HrTestBase):
    def test_undisbursed_loan_not_deducted_from_eos(self):
        emp = self._employee()
        emp.refresh_from_db()
        EmployeeLoan.objects.create(
            employee=emp,
            company=self.company,
            reference="L-UNDISB",
            issue_date=datetime.date(2027, 1, 1),
            principal=Decimal("6000"),
            installment_count=6,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("6000"),
        )
        settlement = create_eos_settlement(
            emp,
            termination_date=datetime.date(2027, 6, 30),
            unused_leave_days=Decimal("0"),
            actor=self.user,
        )
        self.assertEqual(settlement.loan_deduction, Decimal("0.00"))

    def test_overlapping_leave_approval_rejected_and_union_days(self):
        emp = self._employee()
        emp.refresh_from_db()
        first = LeaveRequest.objects.create(
            employee=emp,
            kind="annual",
            start_date=datetime.date(2027, 6, 7),
            end_date=datetime.date(2027, 6, 9),
            days=Decimal("3"),
            status=LeaveRequest.Status.APPROVED,
        )
        second = LeaveRequest.objects.create(
            employee=emp,
            kind="annual",
            start_date=datetime.date(2027, 6, 8),
            end_date=datetime.date(2027, 6, 10),
            days=Decimal("3"),
        )
        resp = self.client.post(f"/api/hr/leave-requests/{second.pk}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        second.refresh_from_db()
        self.assertEqual(second.status, LeaveRequest.Status.PENDING)
        # حتى لو وُجد تداخل قديم في البيانات، الاتحاد 4 أيام لا 6.
        LeaveRequest.objects.filter(pk=second.pk).update(status=LeaveRequest.Status.APPROVED)
        balance = leave_balance(emp, year=2027, as_of_date=datetime.date(2027, 12, 31))
        self.assertEqual(balance["balances"]["annual"]["used"], "4.00")
        self.assertEqual(first.days, Decimal("3"))

    def test_annual_ledger_only_posted_cycles_and_bonus_cycle_year(self):
        emp = self._employee()
        emp.refresh_from_db()
        approved = PayrollCycle.objects.create(
            company=self.company,
            period_start=datetime.date(2027, 11, 1),
            period_end=datetime.date(2027, 11, 30),
            payment_date=datetime.date(2027, 12, 5),
            status=PayrollCycle.Status.APPROVED,
        )
        posted = PayrollCycle.objects.create(
            company=self.company,
            period_start=datetime.date(2027, 12, 1),
            period_end=datetime.date(2027, 12, 31),
            payment_date=datetime.date(2028, 1, 5),
            status=PayrollCycle.Status.APPROVED,
        )
        for cycle, earnings in ((approved, "33000"), (posted, "64000")):
            PayrollResult.objects.create(
                cycle=cycle,
                employee=emp,
                basic_salary_snapshot=Decimal("30000"),
                earnings_total=Decimal(earnings),
                employee_deductions_total=Decimal("0"),
                employer_share_total=Decimal("0"),
                net_pay=Decimal(earnings),
                company_cost=Decimal(earnings),
            )
        # الدورة تُرحَّل بعد إنشاء نتائجها: نتيجة المرتبات سجل تاريخي لا يُعدَّل بعد الترحيل.
        posted.status = PayrollCycle.Status.POSTED
        posted.save(update_fields=["status"])
        component = PayrollComponent.objects.create(
            company=self.company,
            code="BONUS-X",
            name_ar="مكافأة",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("5000"),
        )
        run = BonusRun.objects.create(
            company=self.company,
            title="مكافأة ديسمبر",
            component=component,
            value=Decimal("5000"),
            status=BonusRun.Status.INCLUDED,
        )
        BonusLine.objects.create(
            run=run,
            employee=emp,
            amount=Decimal("5000"),
            included_cycle=posted,
            included_at=timezone.make_aware(datetime.datetime(2028, 1, 10)),
        )
        ledger_2027 = employee_annual_ledger(emp, year=2027)
        self.assertEqual(ledger_2027["payroll_totals"]["earnings"], "64000.00")
        self.assertEqual(len(ledger_2027["monthly_payroll"]), 1)
        self.assertEqual(ledger_2027["bonuses_total"], "5000.00")
        ledger_2028 = employee_annual_ledger(emp, year=2028)
        self.assertEqual(ledger_2028["bonuses_total"], "0.00")

    def test_inverted_contract_dates_clear_400(self):
        emp = self._employee()
        emp.refresh_from_db()
        resp = self.client.post(
            "/api/hr/employee-contracts/",
            {
                "employee": emp.pk,
                "start_date": "2027-06-01",
                "end_date": "2027-01-01",
                "salary": "10000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("لا يمكن أن يسبق", str(resp.data))
        self.assertEqual(EmployeeContract.objects.count(), 0)
