"""مواضع «النهاردة» في `hr/services.py` تقرأ الساعة الموحّدة لا ساعة الجهاز.

كل تست هنا يثبّت `TEST_TODAY` على تاريخ يختلف عن اليوم الحقيقي (شهر مختلف،
أو سنة لاحقة)، ثم يتحقق من السلوك المتوقع على التاريخ المثبت. قبل التوحيد
كان الكود يقرأ `timezone.localdate()`، فيفشل التست لأن القرار اتخذ على
اليوم الحقيقي لا على ساعة الاختبار — وفي الإنتاج الرقمان متطابقان دائمًا.
"""

import datetime
from decimal import Decimal

from django.test import override_settings

from django.core.exceptions import ValidationError

from hr.models import (
    RecruitmentCandidate,
    RecruitmentOffer,
    RecruitmentRequest,
    SalaryIncreaseDecision,
)
from hr.services import (
    apply_salary_increase,
    create_eos_settlement,
    decide_recruitment_offer,
    insurance_wage_gap,
    pay_eos_settlement,
    post_eos_settlement,
    reverse_eos_settlement,
    sync_insurance_wage_with_basic,
)
from hr.tests import HrTestBase


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class TerminatedEmployeeLoanTests(HrTestBase):
    def test_loan_is_refused_when_termination_date_has_passed_on_the_pinned_clock(self):
        # إنهاء خدمة بتاريخ ٢٠٢٧-١٢-٣٠: ماضٍ بالنسبة للساعة المثبتة
        # (٢٠٢٧-١٢-٣١) ومستقبلي بالنسبة لليوم الحقيقي. القرار يتبع الساعة.
        employee = self._employee()
        employee.termination_date = datetime.date(2027, 12, 30)
        employee.save(update_fields=["termination_date"])
        self._fund()
        loan = self.client.post(
            "/api/hr/employee-loans/",
            {
                "employee": employee.pk,
                "reference": "LN-TERM-1",
                "issue_date": str(datetime.date(2027, 12, 1)),
                "principal": "5000",
                "installment_count": 5,
                "installment_amount": "1000",
            },
            format="json",
        )
        self.assertEqual(loan.status_code, 201, loan.content)
        resp = self.client.post(
            f"/api/hr/employee-loans/{loan.data['id']}/disburse/",
            {"treasury_account": self.cash.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("منتهي الخدمة", str(resp.content, "utf-8"))


@override_settings(TEST_TODAY=datetime.date(2027, 3, 15))
class InsuranceReviewMonthTests(HrTestBase):
    def _company_with_review_month(self, month=3, policy="auto"):
        self.company.insurance_review_month = month
        self.company.insurance_wage_policy = policy
        self.company.save(update_fields=["insurance_review_month", "insurance_wage_policy"])

    def test_gap_warning_marks_the_review_month_from_the_pinned_clock(self):
        self._company_with_review_month(month=3)
        employee = self._employee(insured=True, basic="30000", insurance_wage="10000")
        gap = insurance_wage_gap(employee)
        self.assertIsNotNone(gap)
        # الشهر المثبت مارس، وشهر المراجعة مارس ⇒ الشهر الحالي شهر مراجعة.
        self.assertTrue(gap["is_review_month"])

    def test_wage_sync_uses_the_pinned_month_when_no_effective_date_is_given(self):
        self._company_with_review_month(month=3, policy="auto")
        employee = self._employee(insured=True, basic="30000", insurance_wage="10000")
        changed = sync_insurance_wage_with_basic(employee, new_basic=Decimal("30000"))
        self.assertTrue(changed)
        employee.refresh_from_db()
        self.assertEqual(employee.insurance_wage, Decimal("30000.00"))


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class SalaryIncreaseApplyTests(HrTestBase):
    def _approved_decision(self, year=2027, month=6):
        decision = SalaryIncreaseDecision.objects.create(
            company=self.company,
            title="زيادة منتصف السنة",
            increase_type=SalaryIncreaseDecision.IncreaseType.PERCENT,
            value=Decimal("10"),
            scope=SalaryIncreaseDecision.Scope.ALL,
            effective_year=year,
            effective_month=month,
            created_by=self.approver,
        )
        decision.status = SalaryIncreaseDecision.Status.APPROVED
        decision.save(update_fields=["status"])
        return decision

    def test_an_in_force_increase_raises_the_card_on_the_pinned_clock(self):
        employee = self._employee(basic="30000")
        decision = self._approved_decision()
        # السريان ٢٠٢٧-٠٦-٠١ سارٍ بالنسبة للساعة المثبتة (٢٠٢٧-١٢-٣١)
        # ومستقبلي بالنسبة لليوم الحقيقي؛ البطاقة تتبع الساعة.
        apply_salary_increase(decision.pk, actor=self.user)
        employee.refresh_from_db()
        self.assertEqual(employee.basic_salary, Decimal("33000.00"))

    def test_a_still_future_increase_leaves_the_card_alone(self):
        employee = self._employee(basic="30000")
        decision = self._approved_decision(year=2028, month=6)
        apply_salary_increase(decision.pk, actor=self.user)
        employee.refresh_from_db()
        self.assertEqual(employee.basic_salary, Decimal("30000.00"))
        self.assertTrue(employee.salary_history.filter(effective_date=datetime.date(2028, 6, 1)).exists())


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class OfferExpiryTests(HrTestBase):
    def _sent_offer(self, expires_on):
        request = RecruitmentRequest.objects.create(
            company=self.company,
            title="محاسب",
            headcount=2,
            status=RecruitmentRequest.Status.OPEN,
        )
        candidate = RecruitmentCandidate.objects.create(
            request=request, full_name="مرشح اختبار", status=RecruitmentCandidate.Status.OFFER
        )
        return RecruitmentOffer.objects.create(
            candidate=candidate,
            salary=Decimal("8000"),
            start_date=datetime.date(2028, 1, 1),
            branch=self.branch,
            expires_on=expires_on,
            status=RecruitmentOffer.Status.SENT,
        )

    def test_offer_expired_on_the_pinned_clock_is_refused(self):
        # انتهى ٢٠٢٧-١٢-٠١ بالنسبة للساعة المثبتة (٢٠٢٧-١٢-٣١)، ولم ينته
        # بالنسبة لليوم الحقيقي — القرار يتبع الساعة.
        offer = self._sent_offer(datetime.date(2027, 12, 1))
        with self.assertRaises(ValidationError) as caught:
            decide_recruitment_offer(offer.pk, accept=True, employee_code="REC-9", actor=self.user)
        self.assertIn("انتهت صلاحية", str(caught.exception))

    def test_offer_still_live_on_the_pinned_clock_is_accepted(self):
        offer = self._sent_offer(datetime.date(2028, 1, 15))
        decided = decide_recruitment_offer(offer.pk, accept=True, employee_code="REC-10", actor=self.user)
        self.assertEqual(decided.status, RecruitmentOffer.Status.ACCEPTED)


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class EosReversalDateTests(HrTestBase):
    def test_reversal_receipt_is_dated_on_the_pinned_clock(self):
        employee = self._employee(code="E001", basic="30000", hire=datetime.date(2022, 1, 1))
        employee.birth_date = datetime.date(1962, 1, 1)
        employee.save(update_fields=["birth_date"])
        self._fund()
        settlement = create_eos_settlement(
            employee,
            termination_date=datetime.date(2027, 1, 1),
            reason="retirement",
            unused_leave_days=Decimal("0"),
            actor=self.user,
        )
        self.assertGreater(settlement.net_amount, Decimal("0"), f"net={settlement.net_amount}")
        post_eos_settlement(settlement.pk, actor=self.user)
        pay_eos_settlement(
            settlement.pk,
            treasury_account=self.cash,
            actor=self.user,
            payment_date=datetime.date(2027, 6, 1),
        )
        settlement.refresh_from_db()
        reverse_eos_settlement(settlement.pk, actor=self.user)
        settlement.refresh_from_db()
        counter = settlement.payment_reversal_transaction
        self.assertIsNotNone(counter)
        # الحركة العكسية تُسجَّل بيوم العكس على الساعة الموحّدة — لا بتاريخ
        # يسبق الصرف الذي تعكسه.
        self.assertEqual(counter.transaction_date, datetime.date(2027, 12, 31))
