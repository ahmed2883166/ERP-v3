"""أحداث التدقيق في الموارد البشرية: قرارات مالية على الموظف كانت بلا أثر.

المغطّى: تغيير الراتب، صرف السلفة، اعتماد الزيادة، اعتماد المكافآت، حدث
تأميني، سلفة مهمة وتسويتها وعكسها، والتعيين (مقابلة/تقييم/عرض/رفض).
"""

import datetime

from django.test import override_settings
from decimal import Decimal

from accounting.services import get_account
from audit.models import AuditLog
from hr.models import (
    BonusRun,
    BusinessTrip,
    EmployeeLoan,
    PayrollComponent,
    RecruitmentCandidate,
    RecruitmentRequest,
    SalaryIncreaseDecision,
)
from hr.services import (
    approve_bonus_run,
    approve_salary_increase,
    change_employee_salary,
    create_recruitment_offer,
    disburse_loan,
    evaluate_interview,
    pay_trip_advance,
    record_insurance_event,
    settle_business_trip,
    reject_candidate,
    reverse_business_trip,
    schedule_interview,
    settle_trip_difference,
)
from hr.tests import HrTestBase


def events(company, resource_type, object_id=None):
    qs = AuditLog.objects.filter(company=company, resource_type=resource_type)
    if object_id is not None:
        qs = qs.filter(object_id=object_id)
    return list(qs.order_by("pk"))


def marked(company, resource_type, event, object_id=None):
    return [e for e in events(company, resource_type, object_id) if e.details.get("event") == event]


class SalaryAuditTests(HrTestBase):
    def test_salary_change_is_logged_previous_and_new(self):
        employee = self._employee(basic="30000")
        change_employee_salary(
            employee,
            new_salary=Decimal("35000"),
            effective_date=datetime.date(2027, 1, 1),
            change_type="raise",
            reason="ترقية",
            actor=self.user,
        )
        rows = marked(self.company, "employee", "salary_change", employee.pk)
        self.assertEqual(len(rows), 1, [e.details for e in events(self.company, "employee", employee.pk)])
        row = rows[0]
        self.assertEqual(row.user, self.user)
        self.assertEqual(Decimal(row.details["previous_salary"]), Decimal("30000"))
        self.assertEqual(Decimal(row.details["new_salary"]), Decimal("35000"))
        self.assertEqual(row.details["effective_date"], "2027-01-01")
        self.assertEqual(row.details["reason"], "ترقية")

    def test_insurance_event_is_logged_with_action_and_wage(self):
        employee = self._employee(insured=False, insurance_wage="0")
        record_insurance_event(
            employee,
            action="enroll",
            # تاريخ ماضٍ: الحدث المستقبلي لا يغيّر ملف الموظف اليوم (بند 4/6).
            event_date=datetime.date(2025, 1, 1),
            insurance_wage=Decimal("30000"),
            actor=self.user,
        )
        rows = marked(self.company, "employee", "insurance_event", employee.pk)
        self.assertEqual(len(rows), 1, [e.details for e in events(self.company, "employee", employee.pk)])
        self.assertEqual(rows[0].details["action"], "enroll")
        self.assertTrue(rows[0].details["applied"])
        self.assertEqual(Decimal(rows[0].details["insurance_wage"]), Decimal("30000"))

    def test_salary_increase_approval_is_logged(self):
        decision = SalaryIncreaseDecision.objects.create(
            company=self.company,
            title="زيادة 2027",
            increase_type="percent",
            value=Decimal("10"),
            scope="all",
            effective_year=2027,
            effective_month=1,
        )
        approve_salary_increase(decision.pk, actor=self.approver)
        rows = [e for e in events(self.company, "salary_increase_decision", decision.pk) if e.action == "approve"]
        self.assertEqual(
            len(rows), 1, [e.details for e in events(self.company, "salary_increase_decision", decision.pk)]
        )
        self.assertEqual(rows[0].user, self.approver)
        self.assertEqual(rows[0].label, "زيادة 2027")
        self.assertEqual(Decimal(rows[0].details["value"]), Decimal("10"))


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class LoanAuditTests(HrTestBase):
    def test_loan_disbursement_is_logged_with_treasury_and_installments(self):
        self._fund()
        employee = self._employee()
        loan = EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference="LOAN-1",
            issue_date=datetime.date(2027, 1, 1),
            principal=Decimal("10000"),
            installment_count=10,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("10000"),
            receivable_account=get_account(self.company, "1150"),
        )
        disburse_loan(loan, self.cash, actor=self.user, disbursement_date=datetime.date(2027, 1, 5))

        rows = marked(self.company, "employee_loan", "loan_disbursed", loan.pk)
        self.assertEqual(len(rows), 1, [e.details for e in events(self.company, "employee_loan", loan.pk)])
        row = rows[0]
        self.assertEqual(row.user, self.user)
        self.assertEqual(Decimal(row.details["principal"]), Decimal("10000"))
        self.assertEqual(row.details["installments"], 10)
        self.assertEqual(row.details["treasury_account"], self.cash.pk)
        self.assertIsNotNone(row.details["treasury_transaction"])


class BonusRunAuditTests(HrTestBase):
    def test_bonus_run_approval_is_logged_with_total(self):
        self._employee()
        component = PayrollComponent.objects.get(company=self.company, code="TAX")
        run = BonusRun.objects.create(
            company=self.company,
            title="مكافأة يناير",
            component=component,
            scope="all",
            calculation="fixed",
            value=Decimal("500"),
            created_by=self.user,
        )
        approve_bonus_run(run.pk, actor=self.approver)

        rows = [e for e in events(self.company, "bonus_run", run.pk) if e.action == "approve"]
        self.assertEqual(len(rows), 1, [e.details for e in events(self.company, "bonus_run", run.pk)])
        row = rows[0]
        self.assertEqual(row.user, self.approver)
        self.assertEqual(row.details["lines"], 1)
        self.assertEqual(Decimal(row.details["total_amount"]), Decimal("500"))


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class BusinessTripAuditTests(HrTestBase):
    def _trip(self, advance="1000"):
        employee = self._employee()
        return BusinessTrip.objects.create(
            company=self.company,
            employee=employee,
            destination="الإسكندرية",
            start_date=datetime.date(2027, 1, 10),
            end_date=datetime.date(2027, 1, 12),
            daily_allowance=Decimal("500"),
            currency=self.company.currency,
            advance_amount=Decimal(advance),
        )

    def test_advance_and_settlement_reversal_are_logged(self):
        self._fund()
        trip = self._trip()
        pay_trip_advance(trip.pk, self.cash, actor=self.user)
        rows = marked(self.company, "business_trip", "advance_paid", trip.pk)
        self.assertEqual(len(rows), 1, [e.details for e in events(self.company, "business_trip", trip.pk)])
        self.assertEqual(Decimal(rows[0].details["amount"]), Decimal("1000"))

        settle_business_trip(trip.pk, actual_amount=Decimal("1200"), actor=self.user)
        reverse_business_trip(trip.pk, actor=self.user)
        reversed_rows = [e for e in events(self.company, "business_trip", trip.pk) if e.action == "reverse"]
        self.assertEqual(len(reversed_rows), 1, [e.details for e in events(self.company, "business_trip", trip.pk)])
        self.assertEqual(reversed_rows[0].user, self.user)
        self.assertEqual(reversed_rows[0].details["event"], "settlement_reversed")

    def test_difference_settlement_is_logged_with_direction(self):
        self._fund()
        trip = self._trip()
        pay_trip_advance(trip.pk, self.cash, actor=self.user)
        # الفعلي أكبر من السلفة: فرق مستحق للموظف يُصرف له.
        settle_business_trip(trip.pk, actual_amount=Decimal("1200"), actor=self.user)
        settle_trip_difference(trip.pk, self.cash, actor=self.user)

        settled = marked(self.company, "business_trip", "difference_settled", trip.pk)
        self.assertEqual(len(settled), 1, [e.details for e in events(self.company, "business_trip", trip.pk)])
        self.assertEqual(settled[0].details["direction"], "payout")
        self.assertEqual(Decimal(settled[0].details["difference"]), Decimal("200"))
        self.assertEqual(settled[0].details["treasury_account"], self.cash.pk)


class RecruitmentAuditTests(HrTestBase):
    def test_interview_offer_and_rejection_are_logged(self):
        request = RecruitmentRequest.objects.create(
            company=self.company, title="محاسب", status=RecruitmentRequest.Status.OPEN, requested_by=self.user
        )
        candidate = RecruitmentCandidate.objects.create(request=request, full_name="مرشح اختبار")
        interview = schedule_interview(
            candidate.pk, scheduled_at="2027-01-15T10:00:00+02:00", interviewer_name="مدير", actor=self.user
        )
        rows = marked(self.company, "recruitment_candidate", "interview_scheduled", candidate.pk)
        self.assertEqual(len(rows), 1, [e.details for e in events(self.company, "recruitment_candidate", candidate.pk)])
        self.assertEqual(rows[0].details["interview"], interview.pk)

        evaluate_interview(interview.pk, evaluation="جيد", score=8, result="passed", actor=self.user)
        evaluated = marked(self.company, "recruitment_candidate", "interview_evaluated", candidate.pk)
        self.assertEqual(
            len(evaluated), 1, [e.details for e in events(self.company, "recruitment_candidate", candidate.pk)]
        )
        self.assertEqual(Decimal(evaluated[0].details["score"]), Decimal("8"))

        offer = create_recruitment_offer(
            candidate.pk,
            salary=Decimal("20000"),
            start_date=datetime.date(2027, 2, 1),
            branch=self.branch,
            actor=self.user,
        )
        offers = events(self.company, "recruitment_offer", offer.pk)
        self.assertEqual(len(offers), 1, [e.details for e in offers])
        self.assertEqual(offers[0].action, "create")
        self.assertEqual(Decimal(offers[0].details["salary"]), Decimal("20000"))

        reject_candidate(candidate.pk, actor=self.user)
        rejected = [e for e in events(self.company, "recruitment_candidate", candidate.pk) if e.action == "reject"]
        self.assertEqual(
            len(rejected), 1, [e.details for e in events(self.company, "recruitment_candidate", candidate.pk)]
        )
        self.assertEqual(rejected[0].user, self.user)
