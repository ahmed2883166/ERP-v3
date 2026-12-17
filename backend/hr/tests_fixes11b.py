"""اختبارات إصلاحات fixes11b (HR): 4 عكس نهاية الخدمة، 8 أقساط السلف،
9 الإضافي/الجمعة للحضور الفعلي فقط."""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from hr.models import (
    AttendanceRecord,
    EmployeeComponent,
    EmployeeLoan,
    LeaveRequest,
    LoanInstallment,
    PayrollComponent,
)
from hr.services import (
    create_eos_settlement,
    disburse_loan,
    post_eos_settlement,
    reverse_eos_settlement,
)
from hr.tests import HrTestBase, baseline_weekday


class EosReversalSnapshotTests(HrTestBase):
    def test_reverse_restores_previous_termination_and_pension_dates(self):
        # 4) التاريخان مسجلان أصلًا قبل التسوية — العكس يعيدهما لا يصفّرهما.
        emp = self._employee(code="E001", basic="30000", hire="2022-01-01")
        emp.birth_date = datetime.date(1962, 1, 1)  # خدمة بعد الستين: مكافأة م172 موجبة
        emp.termination_date = datetime.date(2024, 6, 30)
        emp.pension_date = datetime.date(2024, 6, 15)
        emp.save(update_fields=("birth_date", "termination_date", "pension_date"))
        emp.refresh_from_db()
        settlement = create_eos_settlement(
            emp,
            termination_date=datetime.date(2025, 1, 1),
            reason="retirement",
            unused_leave_days=Decimal("0"),
            actor=self.user,
        )
        post_eos_settlement(settlement.pk, actor=self.user)
        emp.refresh_from_db()
        self.assertEqual(emp.termination_date, datetime.date(2025, 1, 1))
        self.assertEqual(emp.pension_date, datetime.date(2025, 1, 1))
        settlement.refresh_from_db()
        self.assertEqual(settlement.previous_termination_date, datetime.date(2024, 6, 30))
        self.assertEqual(settlement.previous_pension_date, datetime.date(2024, 6, 15))
        reverse_eos_settlement(settlement.pk, actor=self.user)
        emp.refresh_from_db()
        self.assertEqual(emp.termination_date, datetime.date(2024, 6, 30))
        self.assertEqual(emp.pension_date, datetime.date(2024, 6, 15))
        self.assertEqual(emp.status, "active")


class LoanInstallmentTests(HrTestBase):
    def test_non_divisible_principal_last_installment_takes_remainder(self):
        # 8) 10000 على 3 أقساط: المجموع = الأصل تمامًا.
        emp = self._employee()
        self._fund("100000")
        loan = EmployeeLoan.objects.create(
            employee=emp,
            company=self.company,
            reference="L-ND",
            issue_date=datetime.date(2025, 1, 1),
            principal=Decimal("10000"),
            installment_count=3,
            installment_amount=Decimal("3333.33"),
            outstanding_balance=Decimal("10000"),
        )
        # تاريخ الصرف صريح: سلفة مجدولة إصدارها 2025-01-01 لا تُصرف اليوم.
        _txn, created = disburse_loan(loan, self.cash, actor=self.user, disbursement_date=datetime.date(2025, 1, 1))
        amounts = [row.amount for row in created]
        self.assertEqual(amounts, [Decimal("3333.33"), Decimal("3333.33"), Decimal("3333.34")])
        self.assertEqual(sum(amounts), Decimal("10000.00"))

    def test_installment_amount_overrunning_principal_refused(self):
        emp = self._employee()
        self._fund("100000")
        loan = EmployeeLoan.objects.create(
            employee=emp,
            company=self.company,
            reference="L-OVER",
            issue_date=datetime.date(2025, 1, 1),
            principal=Decimal("1000"),
            installment_count=3,
            installment_amount=Decimal("600"),
            outstanding_balance=Decimal("1000"),
        )
        with self.assertRaises(ValidationError):
            disburse_loan(loan, self.cash, actor=self.user)
        self.assertEqual(loan.installments.count(), 0)
        loan.refresh_from_db()
        self.assertIsNone(loan.disbursement_transaction_id)

    def test_payroll_never_deducts_more_than_outstanding(self):
        # 8) قسطان مستحقان 1000+1000 والرصيد 400 فقط: الخصم 400 لا أكثر.
        emp = self._employee()
        loan = EmployeeLoan.objects.create(
            employee=emp,
            company=self.company,
            reference="L-CAP",
            issue_date=datetime.date(2024, 12, 1),
            principal=Decimal("2000"),
            installment_count=2,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("400"),
        )
        for due in (datetime.date(2025, 1, 10), datetime.date(2025, 1, 20)):
            LoanInstallment.objects.create(loan=loan, due_date=due, amount=Decimal("1000"))
        cycle_id = self._cycle()
        cycle = self._run_cycle_to(cycle_id, "calculated")
        result = cycle.results.get(employee=emp)
        loan_lines = [line for line in result.lines.all() if line.code_snapshot.startswith("LOAN-")]
        self.assertEqual(sum(line.amount for line in loan_lines), Decimal("400.00"))


class OvertimeFridayAttendanceTests(HrTestBase):
    def _assign(self, emp, code, method, value):
        component = PayrollComponent.objects.create(
            company=self.company,
            code=code,
            name_ar=code,
            kind=PayrollComponent.Kind.EARNING,
            method=method,
            default_value=Decimal(value),
        )
        EmployeeComponent.objects.create(
            employee=emp, component=component, value=Decimal(value), effective_from=emp.hire_date
        )

    def test_overtime_and_friday_only_for_actual_attendance(self):
        # 9) غياب/إجازة/عطلة بإضافي مسجل لا تُدفع؛ الجمعة الفعلية فقط.
        emp = self._employee(code="E001", basic="30000")
        self._assign(emp, "OT", PayrollComponent.Method.PER_HOUR, "100")
        self._assign(emp, "FRI", PayrollComponent.Method.FRIDAY_DOUBLE_DAY, "0")
        records = [
            # (date, status, overtime, friday_worked)
            (baseline_weekday(datetime.date(2027, 1, 4)), "present", "2", False),  # إثنين حضور: إضافي يُدفع
            (baseline_weekday(datetime.date(2027, 1, 5)), "absent", "5", True),  # غياب: لا إضافي ولا جمعة
            (baseline_weekday(datetime.date(2027, 1, 8)), "present", "1", True),  # جمعة حضور: يُدفعان
            (baseline_weekday(datetime.date(2027, 1, 11)), "present", "4", False),  # إجازة معتمدة: لا إضافي
            (baseline_weekday(datetime.date(2027, 1, 12)), "leave", "2", False),  # حالة إجازة: لا إضافي
            (baseline_weekday(datetime.date(2027, 1, 15)), "holiday", "3", True),  # عطلة جمعة: لا بدل
        ]
        for work_date, status, overtime, friday in records:
            AttendanceRecord.objects.create(
                employee=emp,
                work_date=work_date,
                status=status,
                overtime_hours=Decimal(overtime),
                friday_worked=friday,
            )
        LeaveRequest.objects.create(
            employee=emp,
            kind="annual",
            start_date=baseline_weekday(datetime.date(2027, 1, 11)),
            end_date=baseline_weekday(datetime.date(2027, 1, 11)),
            days=Decimal("1"),
            status=LeaveRequest.Status.APPROVED,
        )
        cycle_id = self._cycle()
        cycle = self._run_cycle_to(cycle_id, "calculated")
        result = cycle.results.get(employee=emp)
        lines = {line.code_snapshot: line.amount for line in result.lines.all()}
        self.assertEqual(lines["OT"], Decimal("300.00"))  # (2+1) × 100 فقط
        self.assertEqual(lines["FRI"], Decimal("2000.00"))  # يوم جمعة واحد × ضعف اليومية

    def test_attendance_clean_rejects_overtime_without_presence(self):
        emp = self._employee()
        record = AttendanceRecord(
            employee=emp,
            work_date=baseline_weekday(datetime.date(2027, 1, 5)),
            status=AttendanceRecord.Status.ABSENT,
            overtime_hours=Decimal("5"),
        )
        with self.assertRaises(ValidationError):
            record.full_clean()
        friday_on_tuesday = AttendanceRecord(
            employee=emp,
            work_date=baseline_weekday(datetime.date(2027, 1, 5)),
            status=AttendanceRecord.Status.PRESENT,
            friday_worked=True,
        )
        with self.assertRaises(ValidationError):
            friday_on_tuesday.full_clean()
