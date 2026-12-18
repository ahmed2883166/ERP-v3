"""بنود مراجعة 2026-12-13 — القسم الخامس، HR: الباقي (18، 20، 21، 22، 29–31، 33، 36، 38–40)."""

import datetime

from django.test import override_settings
from decimal import Decimal

from accounting.models import JournalLine
from accounting.services import get_account
from core.models import Branch
from hr.models import (
    AttendanceRecord,
    BonusLine,
    BonusRun,
    Employee,
    EmployeeComponent,
    EmployeeInsuranceEvent,
    LeaveRequest,
    PayrollComponent,
    PayrollLiabilitySettlement,
    TaxTableVersion,
)
from hr.services import _open_insurance_debt, approve_bonus_run
from hr.tests import HrTestBase

JAN_2027 = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class LiabilitySettlementGuardTests(HrTestBase):
    """18: تعديل/حذف تسوية التزام مرتبات مرحّلة."""

    def _settlement(self):
        self._fund("100000")
        employee = self._employee()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        resp = self.client.post(
            "/api/hr/payroll-liability-settlements/",
            {
                "treasury_account": self.cash.pk,
                "amount": "5000",
                "settlement_date": "2027-02-06",
                "description": "تسوية",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"], employee

    def test_patch_after_posting_is_refused(self):
        settlement_id, _employee = self._settlement()
        resp = self.client.patch(
            f"/api/hr/payroll-liability-settlements/{settlement_id}/", {"amount": "9000"}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(PayrollLiabilitySettlement.objects.get(pk=settlement_id).amount, Decimal("5000.00"))

    def test_delete_after_posting_is_refused(self):
        settlement_id, _employee = self._settlement()
        resp = self.client.delete(f"/api/hr/payroll-liability-settlements/{settlement_id}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(PayrollLiabilitySettlement.objects.filter(pk=settlement_id).exists())


class BonusLineGuardTests(HrTestBase):
    """20: حذف سطر مكافأة من دورة معتمدة/مُدرجة."""

    def _run_with_line(self):
        component = PayrollComponent.objects.create(
            company=self.company,
            code="BONUS-GUARD",
            name_ar="مكافأة",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            expense_account=get_account(self.company, "6200"),
            payable_account=get_account(self.company, "2200"),
        )
        employee = self._employee()
        resp = self.client.post(
            "/api/hr/bonus-runs/",
            {"title": "مكافأة", "component": component.pk, "scope": "list", "value": "1000"},
            format="json",
        )
        run_id = resp.data["id"]
        resp = self.client.post(
            "/api/hr/bonus-lines/", {"run": run_id, "employee": employee.pk, "amount": "1000"}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return run_id, resp.data["id"]

    def test_delete_line_from_approved_run_is_refused(self):
        run_id, line_id = self._run_with_line()
        self.client.force_authenticate(user=self.approver)
        self.assertEqual(self.client.post(f"/api/hr/bonus-runs/{run_id}/approve/", {}, format="json").status_code, 200)
        self.client.force_authenticate(user=self.user)
        resp = self.client.delete(f"/api/hr/bonus-lines/{line_id}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(BonusLine.objects.filter(pk=line_id).exists())

    def test_delete_line_from_draft_run_is_allowed(self):
        _run_id, line_id = self._run_with_line()
        resp = self.client.delete(f"/api/hr/bonus-lines/{line_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(BonusLine.objects.filter(pk=line_id).exists())


class ApprovedLeaveDeleteTests(HrTestBase):
    """21: حذف إجازة معتمدة داخل فترة مرتبات مرحّلة."""

    def test_delete_refused_inside_posted_period(self):
        employee = self._employee()
        leave = LeaveRequest.objects.create(
            employee=employee,
            kind=LeaveRequest.Kind.ANNUAL,
            start_date=datetime.date(2027, 1, 5),
            end_date=datetime.date(2027, 1, 7),
            days=Decimal("3"),
            status=LeaveRequest.Status.APPROVED,
        )
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        resp = self.client.delete(f"/api/hr/leave-requests/{leave.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(LeaveRequest.objects.filter(pk=leave.pk).exists())

    def test_delete_allowed_outside_posted_period(self):
        employee = self._employee()
        leave = LeaveRequest.objects.create(
            employee=employee,
            kind=LeaveRequest.Kind.ANNUAL,
            start_date=datetime.date(2027, 3, 5),
            end_date=datetime.date(2027, 3, 7),
            days=Decimal("3"),
            status=LeaveRequest.Status.APPROVED,
        )
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        resp = self.client.delete(f"/api/hr/leave-requests/{leave.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)


class TaxTableVersionGuardTests(HrTestBase):
    """22: تعديل/حذف إصدار جدول ضريبي مستخدم."""

    def test_patch_is_refused(self):
        version = TaxTableVersion.objects.first()
        resp = self.client.patch(f"/api/hr/tax-table-versions/{version.pk}/", {"valid_to": "2030-12-31"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        version.refresh_from_db()
        self.assertIsNone(version.valid_to)

    def test_delete_refused_when_a_cycle_uses_it(self):
        self._employee()
        self._cycle()
        version = TaxTableVersion.objects.first()
        resp = self.client.delete(f"/api/hr/tax-table-versions/{version.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(TaxTableVersion.objects.filter(pk=version.pk).exists())


class ComponentProrationTests(HrTestBase):
    """29: عنصر ثابت يبدأ منتصف الشهر كان يُدفع كاملًا."""

    def test_component_starting_mid_month_is_prorated(self):
        employee = self._employee()
        allowance = PayrollComponent.objects.create(
            company=self.company,
            code="HOUSING",
            name_ar="بدل سكن",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            expense_account=get_account(self.company, "6200"),
            payable_account=get_account(self.company, "2200"),
        )
        EmployeeComponent.objects.create(
            employee=employee,
            component=allowance,
            value=Decimal("3000"),
            effective_from=datetime.date(2027, 1, 16),
        )
        cycle = self._run_cycle_to(self._cycle(), "calculated")
        line = cycle.results.get(employee=employee).lines.get(code_snapshot="HOUSING")
        # 16 يومًا من 30 = 1,600 لا 3,000.
        self.assertEqual(line.amount, Decimal("1600.00"))


class DuplicateStatutoryComponentTests(HrTestBase):
    """30: عنصرا ضريبة/تأمين مختلفان لنفس الموظف في فترة متداخلة."""

    def test_second_tax_component_is_refused(self):
        employee = self._employee()
        tax = PayrollComponent.objects.get(company=self.company, code="TAX")
        second = PayrollComponent.objects.create(
            company=self.company,
            code="TAX-2",
            name_ar="ضريبة ثانية",
            kind=PayrollComponent.Kind.DEDUCTION,
            method=PayrollComponent.Method.PROGRESSIVE_TAX,
            payable_account=get_account(self.company, "2110"),
        )
        resp = self.client.post(
            "/api/hr/employee-components/",
            {
                "employee": employee.pk,
                "component": second.pk,
                "value": "0",
                "effective_from": "2027-01-01",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("عنصر قانوني", str(resp.json()))
        self.assertFalse(EmployeeComponent.objects.filter(employee=employee, component=second).exists())
        self.assertTrue(EmployeeComponent.objects.filter(employee=employee, component=tax).exists())


class NegativeValueGuardTests(HrTestBase):
    """31: قيم سالبة/مفرطة بلا حارس."""

    def test_negative_component_default_value_is_refused(self):
        resp = self.client.post(
            "/api/hr/payroll-components/",
            {
                "code": "NEG",
                "name_ar": "سالب",
                "kind": "earning",
                "method": "fixed",
                "default_value": "-500",
                "expense_account": get_account(self.company, "6200").pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_negative_disciplinary_deduction_is_refused(self):
        employee = self._employee()
        resp = self.client.post(
            "/api/hr/employee-disciplinary/",
            {
                "employee": employee.pk,
                "action_date": "2027-01-10",
                "action": "خصم",
                "description": "جزاء",
                "deduction_amount": "-100",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_overtime_hours_are_capped(self):
        employee = self._employee()
        resp = self.client.post(
            "/api/hr/attendance/",
            {
                "employee": employee.pk,
                "work_date": "2027-01-10",
                "status": "present",
                "overtime_hours": "1000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(AttendanceRecord.objects.filter(employee=employee, overtime_hours=Decimal("1000")).exists())

    def test_negative_leave_policy_days_are_refused(self):
        resp = self.client.put(
            "/api/hr/leave-policy/",
            {"annual_days": "-5", "sick_days": "0", "emergency_days": "0"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class InsuranceDebtByEmployeeTests(HrTestBase):
    """33: مديونية التأمينات تُربط بالموظف لا بالاسم."""

    def test_same_name_employees_do_not_share_the_debt(self):
        from accounting.services import post_journal

        first = self._employee(code="E-A")
        second = self._employee(code="E-B")
        entry = post_journal(
            company=self.company,
            entry_date=datetime.date(2027, 1, 31),
            description="مديونية تأمينات",
            lines=[
                {"account": get_account(self.company, "1156"), "debit": Decimal("1200"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2210"), "debit": Decimal("0"), "credit": Decimal("1200")},
            ],
            source_type="payroll",
            source_id="1",
            created_by=self.user,
            branch=self.branch,
        )
        line = JournalLine.objects.filter(entry=entry, account__code="1156").first()
        line.description = f"تأمينات يتحملها الموظف — {first.full_name_ar} [EMP-{first.pk}]"
        line.save(update_fields=["description"])
        self.assertEqual(_open_insurance_debt(self.company, first), Decimal("1200.00"))
        self.assertEqual(_open_insurance_debt(self.company, second), Decimal("0.00"))


class OfferAcceptanceGuardTests(HrTestBase):
    """36: قبول عرض منتهٍ/بعد رفض المرشح/بعد شغل الوظيفة."""

    def _offer(self, expires_on=None):
        from hr.models import RecruitmentCandidate, RecruitmentOffer, RecruitmentRequest

        request = RecruitmentRequest.objects.create(
            company=self.company,
            title="محاسب",
            department=None,
            position=None,
            headcount=1,
            status=RecruitmentRequest.Status.OPEN,
        )
        candidate = RecruitmentCandidate.objects.create(
            request=request,
            full_name="مرشح اختبار",
            status=RecruitmentCandidate.Status.OFFER,
        )
        return RecruitmentOffer.objects.create(
            candidate=candidate,
            salary=Decimal("10000"),
            start_date=datetime.date(2027, 2, 1),
            branch=self.branch,
            expires_on=expires_on,
            status=RecruitmentOffer.Status.SENT,
        )

    def test_expired_offer_cannot_be_accepted(self):
        from hr.services import decide_recruitment_offer

        offer = self._offer(expires_on=datetime.date(2026, 1, 1))
        with self.assertRaises(Exception) as ctx:
            decide_recruitment_offer(offer.pk, accept=True, actor=self.user)
        self.assertIn("انتهت صلاحية", str(ctx.exception))
        self.assertEqual(Employee.objects.filter(company=self.company, code__startswith="REC-").count(), 0)

    def test_rejected_candidate_offer_cannot_be_accepted(self):
        from hr.models import RecruitmentCandidate
        from hr.services import decide_recruitment_offer

        offer = self._offer()
        offer.candidate.status = RecruitmentCandidate.Status.REJECTED
        offer.candidate.save(update_fields=["status"])
        with self.assertRaises(Exception) as ctx:
            decide_recruitment_offer(offer.pk, accept=True, actor=self.user)
        self.assertIn("مرفوض", str(ctx.exception))

    def test_filled_request_offer_cannot_be_accepted(self):
        from hr.models import RecruitmentRequest
        from hr.services import decide_recruitment_offer

        offer = self._offer()
        offer.candidate.request.status = RecruitmentRequest.Status.FILLED
        offer.candidate.request.save(update_fields=["status"])
        with self.assertRaises(Exception) as ctx:
            decide_recruitment_offer(offer.pk, accept=True, actor=self.user)
        self.assertIn("FILLED", str(ctx.exception))


class LeaveSpanningYearTests(HrTestBase):
    """38: إجازة عابرة لنهاية السنة وعدد أيام لا يطابق المدة."""

    def test_leave_spanning_year_end_is_approved_per_year_share(self):
        employee = self._employee()
        # 15 يوم عمل من 20 ديسمبر إلى 10 يناير: 10 أيام في 2026 و5 في 2027.
        resp = self.client.post(
            "/api/hr/leave-requests/",
            {
                "employee": employee.pk,
                "kind": "annual",
                "start_date": "2026-12-20",
                "end_date": "2027-01-10",
                "days": "15",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        leave_id = resp.data["id"]
        resp = self.client.post(f"/api/hr/leave-requests/{leave_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_days_bigger_than_the_period_is_refused(self):
        employee = self._employee()
        resp = self.client.post(
            "/api/hr/leave-requests/",
            {
                "employee": employee.pk,
                "kind": "unpaid",
                "start_date": "2027-01-03",
                "end_date": "2027-02-01",
                "days": "40",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class InsuranceEventGuardTests(HrTestBase):
    """39: تعديل/حذف حدث تأميني يتجاوز الخدمة."""

    def test_patch_and_delete_are_refused(self):
        employee = self._employee()
        event = EmployeeInsuranceEvent.objects.create(
            employee=employee,
            action="start",
            event_date=datetime.date(2027, 1, 5),
            insurance_wage_snapshot=Decimal("30000"),
        )
        resp = self.client.patch(f"/api/hr/employee-insurance-events/{event.pk}/", {"action": "stop"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.delete(f"/api/hr/employee-insurance-events/{event.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(EmployeeInsuranceEvent.objects.filter(pk=event.pk).exists())


class BonusRunBranchLinesTests(HrTestBase):
    """40: اعتماد دورة مكافآت بسطور يدوية لفرع آخر."""

    def test_manual_line_from_another_branch_blocks_approval(self):
        component = PayrollComponent.objects.create(
            company=self.company,
            code="BONUS-BRANCH",
            name_ar="مكافأة",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            expense_account=get_account(self.company, "6200"),
            payable_account=get_account(self.company, "2200"),
        )
        other = Branch.objects.create(company=self.company, name="فرع آخر")
        outsider = Employee.objects.create(
            company=self.company,
            code="E-OUT",
            full_name_ar="موظف فرع آخر",
            branch=other,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("10000"),
            currency=self.company.currency,
        )
        run = BonusRun.objects.create(
            company=self.company,
            title="مكافأة",
            component=component,
            scope=BonusRun.Scope.LIST,
            value=Decimal("1000"),
            created_by=self.approver,
        )
        BonusLine.objects.create(run=run, employee=outsider, amount=Decimal("1000"))
        with self.assertRaises(Exception) as ctx:
            approve_bonus_run(run.pk, actor=self.user, branch=self.branch)
        self.assertIn("فرع آخر", str(ctx.exception))
        run.refresh_from_db()
        self.assertEqual(run.status, BonusRun.Status.DRAFT)
