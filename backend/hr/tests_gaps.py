"""اختبارات فجوات HR (5–11): توظيف، زيادات جماعية، نهاية خدمة مسجلة،
دورات مكافآت، مهمات عمل، أسرة/تأمين/مزايا، كشف سنوي."""

import datetime
from decimal import Decimal

from django.db import connection
from django.test import override_settings

from accounting.models import JournalLine
from core.models import Currency
from hr.models import (
    BonusLine,
    BonusRun,
    BusinessTrip,
    Employee,
    EmployeeLoan,
    EndOfServiceSettlement,
    PayrollComponent,
    PayrollResult,
    RecruitmentCandidate,
    RecruitmentRequest,
    SalaryIncreaseDecision,
)
from hr.services import disburse_loan, salary_for_date
from hr.tests import HrTestBase

FEB_2027 = (datetime.date(2027, 2, 1), datetime.date(2027, 2, 28))


class RecruitmentTests(HrTestBase):
    def test_full_flow_offer_accept_creates_employee_and_fills_request(self):
        resp = self.client.post(
            "/api/hr/recruitment-requests/",
            {"title": "محاسب", "headcount": 1, "justification": "توسع"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        req_id = resp.data["id"]
        # فتح قبل الاعتماد مرفوض
        resp = self.client.post(f"/api/hr/recruitment-requests/{req_id}/open/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        for action in ("approve", "open"):
            resp = self.client.post(f"/api/hr/recruitment-requests/{req_id}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            "/api/hr/recruitment-candidates/",
            {"request": req_id, "full_name": "مرشح ناجح", "phone": "0100"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        candidate_id = resp.data["id"]
        resp = self.client.post(
            f"/api/hr/recruitment-candidates/{candidate_id}/schedule-interview/",
            {"scheduled_at": "2027-01-10T10:00:00Z", "interviewer_name": "المدير"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        interview_id = resp.data["id"]
        self.assertEqual(RecruitmentCandidate.objects.get(pk=candidate_id).status, "interview")
        resp = self.client.post(
            f"/api/hr/recruitment-interviews/{interview_id}/evaluate/",
            {"evaluation": "ممتاز", "score": "90", "result": "passed"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            f"/api/hr/recruitment-candidates/{candidate_id}/create-offer/",
            {"salary": "20000", "start_date": "2027-02-01", "branch": self.branch.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        offer_id = resp.data["id"]
        resp = self.client.post(f"/api/hr/recruitment-offers/{offer_id}/accept/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        employee = Employee.objects.get(pk=resp.data["employee"])
        self.assertEqual(employee.basic_salary, Decimal("20000"))
        self.assertEqual(employee.hire_date, datetime.date(2027, 2, 1))
        self.assertEqual(RecruitmentCandidate.objects.get(pk=candidate_id).status, "hired")
        self.assertEqual(RecruitmentRequest.objects.get(pk=req_id).status, "filled")
        # قبول ثانٍ مرفوض
        resp = self.client.post(f"/api/hr/recruitment-offers/{offer_id}/accept/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)


class SalaryIncreaseTests(HrTestBase):
    def test_apply_once_and_payroll_uses_new_salary_from_effective_month_only(self):
        emp = self._employee(code="E001", basic="30000")
        other = self._employee(code="E002", basic="10000")
        resp = self.client.post(
            "/api/hr/salary-increase-decisions/",
            {
                "title": "زيادة فبراير",
                "increase_type": "percent",
                "value": "10",
                "scope": "all",
                "excluded_employees": [other.pk],
                "effective_year": 2027,
                "effective_month": 2,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        decision_id = resp.data["id"]
        # تطبيق قبل الاعتماد مرفوض
        resp = self.client.post(f"/api/hr/salary-increase-decisions/{decision_id}/apply/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/hr/salary-increase-decisions/{decision_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/hr/salary-increase-decisions/{decision_id}/apply/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        emp.refresh_from_db()
        other.refresh_from_db()
        # السريان فبراير 2027 مستقبلي: الزيادة في السجل التاريخي وحده،
        # وبطاقة الموظف تبقى على الراتب الساري اليوم (مراجعة 15/12 — بند D4).
        self.assertEqual(emp.basic_salary, Decimal("30000.00"))
        self.assertEqual(salary_for_date(emp, datetime.date(2027, 2, 1)), Decimal("33000.00"))
        self.assertEqual(other.basic_salary, Decimal("10000"))
        history = emp.salary_history.get()
        self.assertEqual(history.effective_date, datetime.date(2027, 2, 1))
        self.assertEqual(history.previous_salary, Decimal("30000.00"))
        # لا يُطبَّق مرتين
        resp = self.client.post(f"/api/hr/salary-increase-decisions/{decision_id}/apply/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(SalaryIncreaseDecision.objects.get(pk=decision_id).lines.count(), 1)
        # مرتب يناير بالقديم وفبراير بالجديد
        jan = self._cycle()
        self._run_cycle_to(jan, "calculated")
        self.assertEqual(
            PayrollResult.objects.get(cycle_id=jan, employee=emp).basic_salary_snapshot, Decimal("30000.00")
        )
        feb = self._cycle(period=FEB_2027, payment="2027-03-05")
        self._run_cycle_to(feb, "calculated")
        self.assertEqual(
            PayrollResult.objects.get(cycle_id=feb, employee=emp).basic_salary_snapshot, Decimal("33000.00")
        )


# تواريخ السيناريو ٢٠٢٧ ماضية بتثبيت الساعة في الاختبار (core.clock.TEST_TODAY)
# لا بتغيير تواريخه: حارس المستند المالي يرفض تاريخًا مستقبليًا، و«النهاردة»
# الحقيقي تجاوز نطاق الملف.
@override_settings(TEST_TODAY=datetime.date(2027, 3, 31))
class EndOfServiceSettlementTests(HrTestBase):
    def test_draft_then_explicit_post_pay_and_reverse(self):
        emp = self._employee(code="E001", basic="30000", hire="2022-01-01")
        # مصر م172: ميلاد 1962-01-01 يعني الستين عند التعيين، فالخدمة
        # كلها بعد الستين: 5 سنوات = 2.5 شهر.
        emp.birth_date = datetime.date(1962, 1, 1)
        emp.save(update_fields=["birth_date"])
        self._fund("500000")
        loan = EmployeeLoan.objects.create(
            employee=emp,
            company=self.company,
            reference="L1",
            issue_date=datetime.date(2026, 12, 1),
            principal=Decimal("6000"),
            installment_count=6,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("6000"),
        )
        disburse_loan(loan, self.cash, actor=self.user, confirm_negative_treasury=True)
        resp = self.client.post(
            "/api/hr/eos-settlements/",
            {"employee": emp.pk, "termination_date": "2027-01-01", "reason": "retirement", "unused_leave_days": "10"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement_id = resp.data["id"]
        # 5 سنوات = 2.5 شهر × 30000 = 75000 + بدل إجازة 10000 − سلف 6000
        self.assertEqual(Decimal(resp.data["eos_amount"]), Decimal("75000.00"))
        self.assertEqual(Decimal(resp.data["unused_leave_amount"]), Decimal("10000.00"))
        self.assertEqual(Decimal(resp.data["loan_deduction"]), Decimal("6000.00"))
        self.assertEqual(Decimal(resp.data["net_amount"]), Decimal("79000.00"))
        # مسودة فقط: لا قيد ولا إنهاء خدمة تلقائي
        emp.refresh_from_db()
        self.assertEqual(emp.status, "active")
        self.assertIsNone(EndOfServiceSettlement.objects.get(pk=settlement_id).journal_entry)
        resp = self.client.post(f"/api/hr/eos-settlements/{settlement_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        settlement = EndOfServiceSettlement.objects.get(pk=settlement_id)
        lines = {
            line.account.code: (line.debit, line.credit)
            for line in JournalLine.objects.filter(entry=settlement.journal_entry)
        }
        self.assertEqual(lines["6200"], (Decimal("85000.00"), Decimal("0.00")))
        self.assertEqual(lines["1150"], (Decimal("0.00"), Decimal("6000.00")))
        self.assertEqual(lines["2200"], (Decimal("0.00"), Decimal("79000.00")))
        emp.refresh_from_db()
        loan.refresh_from_db()
        self.assertEqual(emp.status, "retired")
        self.assertEqual(emp.termination_date, datetime.date(2027, 1, 1))
        self.assertEqual(loan.status, "settled")
        self.assertEqual(loan.outstanding_balance, Decimal("0.00"))
        resp = self.client.post(
            f"/api/hr/eos-settlements/{settlement_id}/pay/",
            {"treasury_account": self.cash.pk, "confirm_negative_treasury": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(EndOfServiceSettlement.objects.get(pk=settlement_id).status, "paid")
        # عكس الصرف ثم عكس الترحيل يعيد كل شيء
        resp = self.client.post(f"/api/hr/eos-settlements/{settlement_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "posted")
        resp = self.client.post(f"/api/hr/eos-settlements/{settlement_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "reversed")
        emp.refresh_from_db()
        loan.refresh_from_db()
        self.assertEqual(emp.status, "active")
        self.assertIsNone(emp.termination_date)
        self.assertEqual(loan.outstanding_balance, Decimal("6000.00"))


class BonusRunTests(HrTestBase):
    def test_approved_run_pulled_into_next_payroll_once(self):
        emp = self._employee(code="E001", basic="30000")
        component = PayrollComponent.objects.create(
            company=self.company,
            code="BONUS",
            name_ar="مكافأة",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.MANUAL,
        )
        resp = self.client.post(
            "/api/hr/bonus-runs/",
            {
                "title": "مكافأة يناير",
                "component": component.pk,
                "scope": "list",
                "employees": [emp.pk],
                "calculation": "fixed",
                "value": "5000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        run_id = resp.data["id"]
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/hr/bonus-runs/{run_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(BonusLine.objects.filter(run_id=run_id).count(), 1)
        jan = self._cycle()
        self._run_cycle_to(jan, "calculated")
        result = PayrollResult.objects.get(cycle_id=jan, employee=emp)
        bonus_lines = [line for line in result.lines.all() if line.calculation_snapshot.get("method") == "bonus_run"]
        self.assertEqual(len(bonus_lines), 1)
        self.assertEqual(bonus_lines[0].amount, Decimal("5000.00"))
        # إعادة احتساب نفس الدورة لا تكررها
        self._run_cycle_to(jan, "calculated")
        result = PayrollResult.objects.get(cycle_id=jan, employee=emp)
        self.assertEqual(
            len([line for line in result.lines.all() if line.calculation_snapshot.get("method") == "bonus_run"]), 1
        )
        # دورة فبراير لا تسحبها مرة أخرى
        feb = self._cycle(period=FEB_2027, payment="2027-03-05")
        self._run_cycle_to(feb, "calculated")
        feb_result = PayrollResult.objects.get(cycle_id=feb, employee=emp)
        self.assertEqual(
            len([line for line in feb_result.lines.all() if line.calculation_snapshot.get("method") == "bonus_run"]), 0
        )
        # اعتماد يناير يؤكد الإدراج ويقفل الدورة (بمعتمِد غير المنشئ)
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/hr/payroll-cycles/{jan}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        line = BonusLine.objects.get(run_id=run_id)
        self.assertIsNotNone(line.included_at)
        self.assertEqual(BonusRun.objects.get(pk=run_id).status, "included")


# تواريخ السيناريو ٢٠٢٧ ماضية بتثبيت الساعة في الاختبار (core.clock.TEST_TODAY)
# لا بتغيير تواريخه: حارس المستند المالي يرفض تاريخًا مستقبليًا، و«النهاردة»
# الحقيقي تجاوز نطاق الملف.
@override_settings(TEST_TODAY=datetime.date(2027, 3, 31))
class BusinessTripTests(HrTestBase):
    def _trip(self, emp, advance):
        usd, _ = Currency.objects.get_or_create(code="USD", defaults={"name_ar": "دولار"})
        resp = self.client.post(
            "/api/hr/business-trips/",
            {
                "employee": emp.pk,
                "destination": "دبي",
                "start_date": "2027-01-10",
                "end_date": "2027-01-12",
                "daily_allowance": "100",
                "currency": usd.pk,
                "exchange_rate": "50",
                "advance_amount": advance,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_advance_settle_pay_difference(self):
        emp = self._employee()
        self._fund("500000")
        trip_id = self._trip(emp, "10000")
        resp = self.client.post(
            f"/api/hr/business-trips/{trip_id}/pay-advance/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        # فعلي 360 دولار × 50 = 18000، الفرق 8000 مستحق للموظف
        resp = self.client.post(f"/api/hr/business-trips/{trip_id}/settle/", {"actual_amount": "360"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["difference_amount"]), Decimal("8000.00"))
        self.assertEqual(resp.data["status"], "settled")
        trip = BusinessTrip.objects.get(pk=trip_id)
        lines = {
            line.account.code: (line.debit, line.credit)
            for line in JournalLine.objects.filter(entry=trip.settlement_journal_entry)
        }
        self.assertEqual(lines["6000"], (Decimal("18000.00"), Decimal("0.00")))
        self.assertEqual(lines["1160"], (Decimal("0.00"), Decimal("10000.00")))
        self.assertEqual(lines["2120"], (Decimal("0.00"), Decimal("8000.00")))
        resp = self.client.post(
            f"/api/hr/business-trips/{trip_id}/settle-difference/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "closed")

    def test_settle_refund_difference(self):
        emp = self._employee()
        self._fund("500000")
        trip_id = self._trip(emp, "10000")
        advance = self.client.post(
            f"/api/hr/business-trips/{trip_id}/pay-advance/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(advance.status_code, 200, advance.content)
        # فعلي 120 × 50 = 6000، يرد الموظف 4000
        resp = self.client.post(f"/api/hr/business-trips/{trip_id}/settle/", {"actual_amount": "120"}, format="json")
        # الفحص قبل أي فهرسة في resp.data: رد 400 قائمة أخطاء، وفهرستها
        # بمفتاح نصي ترمي TypeError يخفي السبب الحقيقي.
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["difference_amount"]), Decimal("-4000.00"))
        resp = self.client.post(
            f"/api/hr/business-trips/{trip_id}/settle-difference/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "closed")
        trip = BusinessTrip.objects.get(pk=trip_id)
        self.assertEqual(trip.difference_transaction.kind, "RECEIPT")
        self.assertEqual(trip.difference_transaction.amount, Decimal("4000.00"))


class FamilyInsuranceBenefitsTests(HrTestBase):
    def test_crud_encryption_and_insurance_event_effect(self):
        emp = self._employee()
        resp = self.client.post(
            "/api/hr/employee-family-members/",
            {
                "employee": emp.pk,
                "full_name": "ابن الموظف",
                "relationship": "son",
                "birth_date": "2015-05-01",
                "is_dependent": True,
                "national_id": "31505011234567",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["national_id"], "31505011234567")
        with connection.cursor() as cursor:
            cursor.execute("SELECT national_id FROM hr_employeefamilymember WHERE id = %s", [resp.data["id"]])
            raw = cursor.fetchone()[0]
        self.assertTrue(raw.startswith("enc:v1:"), raw)
        resp = self.client.post(
            "/api/hr/employee-insurance-events/",
            {
                "employee": emp.pk,
                "action": "wage_change",
                # تاريخ ماضٍ: تعديل أجر التأمين يسري في تاريخه لا قبلها،
                # والحدث المستقبلي يُحفظ ولا يغيّر ملف الموظف اليوم (بند 4/6).
                "event_date": "2026-06-15",
                "insurance_wage_snapshot": "35000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        emp.refresh_from_db()
        self.assertEqual(emp.insurance_wage, Decimal("35000.00"))
        self.assertTrue(emp.is_insured)
        resp = self.client.post(
            "/api/hr/employee-benefits/",
            {
                "employee": emp.pk,
                "benefit_type": "medical",
                "provider": "شركة تأمين",
                "monthly_cost": "1000",
                "employee_share": "200",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(
            "/api/hr/employee-benefits/",
            {"employee": emp.pk, "benefit_type": "medical", "monthly_cost": "100", "employee_share": "200"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        for path in ("employee-family-members", "employee-insurance-events", "employee-benefits"):
            resp = self.client.get(f"/api/hr/{path}/?employee={emp.pk}")
            self.assertEqual(resp.status_code, 200, resp.content)
            self.assertEqual(len(resp.data["results"]), 1)


class AnnualLedgerTests(HrTestBase):
    def test_consolidated_annual_ledger(self):
        emp = self._employee(code="E001", basic="30000", hire="2022-01-01")
        emp.birth_date = datetime.date(1960, 1, 1)
        emp.save(update_fields=["birth_date"])
        jan = self._cycle()
        # الكشف السنوي يحسب الدورات المرحّلة فقط.
        self._run_cycle_to(jan, "posted")
        self.client.post(
            "/api/hr/employee-bonuses/",
            {"employee": emp.pk, "bonus_date": "2027-03-01", "amount": "2000", "reason": "أداء"},
            format="json",
        )
        self.client.post(
            "/api/hr/employee-disciplinary/",
            {"employee": emp.pk, "action_date": "2027-03-02", "action": "warning", "description": "تأخير"},
            format="json",
        )
        resp = self.client.get(f"/api/hr/employees/{emp.pk}/annual-ledger/?year=2027")
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.data
        self.assertEqual(len(data["monthly_payroll"]), 1)
        self.assertEqual(Decimal(data["payroll_totals"]["earnings"]), Decimal("30000.00"))
        self.assertEqual(Decimal(data["bonuses_total"]), Decimal("2000.00"))
        self.assertEqual(len(data["disciplinary"]), 1)
        self.assertIn("annual", data["leave_balance"])
        self.assertGreater(Decimal(data["eos_accrual"]["accrued_total"]), Decimal("0"))
        self.assertGreater(Decimal(data["eos_accrual"]["accrued_during_year"]), Decimal("0"))
