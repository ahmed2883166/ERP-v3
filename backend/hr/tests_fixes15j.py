"""fixes15j: تاريخ صرف السلفة الفعلي + قفل تعديل الإجازة المعتمدة."""

import datetime

from django.test import override_settings
from decimal import Decimal

from hr.models import EmployeeLoan, LeaveRequest, PayrollCycle
from hr.services import disburse_loan
from hr.tests import HrTestBase


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class LoanDisbursementDateTests(HrTestBase):
    def test_movement_and_journal_use_actual_disbursement_date(self):
        emp = self._employee()
        self._fund("100000")
        loan = EmployeeLoan.objects.create(
            employee=emp,
            company=self.company,
            reference="L-DATE",
            issue_date=datetime.date(2027, 1, 1),
            principal=Decimal("10000"),
            installment_count=2,
            installment_amount=Decimal("5000"),
            outstanding_balance=Decimal("10000"),
        )
        txn, _created = disburse_loan(
            loan,
            self.cash,
            actor=self.user,
            disbursement_date=datetime.date(2027, 1, 10),
        )
        self.assertEqual(txn.transaction_date, datetime.date(2027, 1, 10))
        self.assertEqual(txn.journal_entry.entry_date, datetime.date(2027, 1, 10))
        loan.refresh_from_db()
        self.assertEqual(loan.issue_date, datetime.date(2027, 1, 1))

    def test_installments_start_from_disbursement_date_not_issue_date(self):
        # إصدار 1 يناير وصرف فعلي 15 مارس: أول قسط 15 أبريل (بعد شهر من
        # الصرف، بند M-050) لا 1 يناير، فلا تظهر أقساط مستحقة قبل استلام
        # الموظف السلفة ولا في شهر الصرف نفسه.
        emp = self._employee()
        self._fund("100000")
        loan = EmployeeLoan.objects.create(
            employee=emp,
            company=self.company,
            reference="L-INST-DATE",
            issue_date=datetime.date(2027, 1, 1),
            principal=Decimal("3000"),
            installment_count=3,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("3000"),
        )
        _txn, created = disburse_loan(
            loan,
            self.cash,
            actor=self.user,
            disbursement_date=datetime.date(2027, 3, 15),
        )
        self.assertEqual(
            [row.due_date for row in created],
            [
                datetime.date(2027, 4, 15),
                datetime.date(2027, 5, 15),
                datetime.date(2027, 6, 15),
            ],
        )


class ApprovedLeaveEditTests(HrTestBase):
    def _leave(self, status=LeaveRequest.Status.APPROVED):
        return LeaveRequest.objects.create(
            employee=self._employee(),
            kind=LeaveRequest.Kind.ANNUAL,
            start_date=datetime.date(2027, 1, 10),
            end_date=datetime.date(2027, 1, 12),
            days=Decimal("3"),
            status=status,
        )

    def test_patch_approved_leave_dates_refused_unchanged(self):
        leave = self._leave()
        resp = self.client.patch(
            f"/api/hr/leave-requests/{leave.pk}/",
            {"start_date": "2027-01-15", "end_date": "2027-01-17", "days": "3"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        leave.refresh_from_db()
        self.assertEqual(leave.start_date, datetime.date(2027, 1, 10))
        self.assertEqual(leave.end_date, datetime.date(2027, 1, 12))
        self.assertEqual(leave.days, Decimal("3"))

    def test_patch_leave_touching_posted_payroll_refused(self):
        leave = self._leave(status=LeaveRequest.Status.PENDING)
        PayrollCycle.objects.create(
            company=self.company,
            period_start=datetime.date(2027, 1, 1),
            period_end=datetime.date(2027, 1, 31),
            payment_date=datetime.date(2027, 2, 5),
            status=PayrollCycle.Status.POSTED,
            rule_set=self.ruleset,
        )
        resp = self.client.patch(
            f"/api/hr/leave-requests/{leave.pk}/",
            {"end_date": "2027-01-13", "days": "4"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        leave.refresh_from_db()
        self.assertEqual(leave.end_date, datetime.date(2027, 1, 12))
        self.assertEqual(leave.days, Decimal("3"))


class EmployeeComponentValidationTests(HrTestBase):
    def _component(self, company=None, code="ALLOW"):
        from hr.models import PayrollComponent

        return PayrollComponent.objects.create(
            company=company or self.company,
            code=code,
            name_ar=code,
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("1000"),
        )

    def _payload(self, emp, component, start, end, value="1000"):
        return {
            "employee": emp.pk,
            "component": component.pk,
            "value": value,
            "effective_from": str(start),
            "effective_to": str(end) if end else None,
            "is_active": True,
        }

    def test_cross_company_component_refused_create_and_update(self):
        from hr.models import EmployeeComponent
        from hr.tests import make_company

        emp = self._employee()
        other_company, _branch, _user, _roles = make_company(username="admin2")
        foreign = self._component(company=other_company, code="FOREIGN")
        resp = self.client.post(
            "/api/hr/employee-components/",
            self._payload(emp, foreign, datetime.date(2027, 1, 1), datetime.date(2027, 1, 31)),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(EmployeeComponent.objects.filter(employee=emp, component=foreign).count(), 0)
        own = self._component()
        created = self.client.post(
            "/api/hr/employee-components/",
            self._payload(emp, own, datetime.date(2027, 1, 1), datetime.date(2027, 1, 31)),
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        resp = self.client.patch(
            f"/api/hr/employee-components/{created.data['id']}/",
            {"component": foreign.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(EmployeeComponent.objects.get(pk=created.data["id"]).component_id, own.pk)

    def test_overlapping_active_periods_refused_consecutive_allowed(self):
        emp = self._employee()
        component = self._component()
        first = self.client.post(
            "/api/hr/employee-components/",
            self._payload(emp, component, datetime.date(2027, 1, 1), datetime.date(2027, 1, 31)),
            format="json",
        )
        self.assertEqual(first.status_code, 201, first.content)
        for start, end in (
            (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31)),  # كامل
            (datetime.date(2027, 1, 15), datetime.date(2027, 1, 31)),  # جزئي
        ):
            resp = self.client.post(
                "/api/hr/employee-components/",
                self._payload(emp, component, start, end),
                format="json",
            )
            self.assertEqual(resp.status_code, 400, resp.content)
        consecutive = self.client.post(
            "/api/hr/employee-components/",
            self._payload(emp, component, datetime.date(2027, 2, 1), datetime.date(2027, 2, 28), value="1200"),
            format="json",
        )
        self.assertEqual(consecutive.status_code, 201, consecutive.content)
