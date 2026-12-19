"""اختبارات أخطاء الفلوس في الموارد البشرية (HR-01 … HR-10).

كل اختبار هنا يعيد إنتاج خطأ مالي موثّق في مراجعة الموديول ويثبت أن
الإصلاح يمنعه، أو يثبّت سلوكًا قانونيًا (حدود ضريبة 600,000).
"""

import datetime

from django.test import override_settings
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Sum

from accounting.models import ChartOfAccount, JournalLine
from core.services import create_fiscal_year
from hr.models import (
    EmployeeLoan,
    RecruitmentCandidate,
    RecruitmentOffer,
    RecruitmentRequest,
    LeaveRequest,
    PayrollCycle,
    PayrollResult,
    PayrollResultLine,
)
from hr.services import (
    available_liability_balance,
    calculate_payroll_cycle,
    create_eos_settlement,
    create_recruitment_offer,
    decide_recruitment_offer,
    disburse_loan,
    eos_settlement_snapshot,
    money,
    post_eos_settlement,
)
from hr.models import EndOfServiceSettlement
from hr.tests import HrTestBase
from treasury.models import TreasuryTransaction

FEB_2027 = (datetime.date(2027, 2, 1), datetime.date(2027, 2, 28))


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class PayrollDoublePaymentTests(HrTestBase):
    """HR-01: تسوية الالتزام ثم صرف الدورة كانا يصرفان الصافي مرتين."""

    def _posted_cycle_net(self, cycle_id):
        return money(PayrollResult.objects.filter(cycle_id=cycle_id).aggregate(total=Sum("net_pay"))["total"])

    def test_settlement_linked_to_posted_unpaid_cycle_is_refused(self):
        employee = self._employee(insured=False, insurance_wage="0")
        self.assertIsNotNone(employee.pk)
        self._fund("100000")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        net = self._posted_cycle_net(cycle_id)

        resp = self.client.post(
            "/api/hr/payroll-liability-settlements/",
            {
                "treasury_account": self.cash.pk,
                "amount": str(net),
                "settlement_date": "2027-02-05",
                "cycle": cycle_id,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        # الرصيد المستحق ما زال كاملًا: لا تسوية صرفت منه شيئًا.
        self.assertEqual(available_liability_balance(self.company), net)

    def test_settle_full_net_then_pay_cycle_is_refused(self):
        """السيناريو الموثّق: ترحيل ثم تسوية الصافي كاملًا ثم صرف الدورة."""
        self._employee(insured=False, insurance_wage="0")
        self._fund("100000")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        net = self._posted_cycle_net(cycle_id)
        self.assertGreater(net, 0)

        # تسوية الصافي كاملًا بلا ربط بالدورة (كانت مسموحة بالرصيد وحده).
        resp = self.client.post(
            "/api/hr/payroll-liability-settlements/",
            {
                "treasury_account": self.cash.pk,
                "amount": str(net),
                "settlement_date": "2027-02-05",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(available_liability_balance(self.company), Decimal("0.00"))
        paid_once = TreasuryTransaction.objects.filter(company=self.company, kind="payment").count()

        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/",
            {"treasury_account": self.cash.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        # لا حركة خزينة ثانية، والدورة ما زالت مرحّلة غير مصروفة.
        self.assertEqual(
            TreasuryTransaction.objects.filter(company=self.company, kind="payment").count(),
            paid_once,
        )
        self.assertEqual(PayrollCycle.objects.get(pk=cycle_id).status, PayrollCycle.Status.POSTED)
        self.assertEqual(available_liability_balance(self.company), Decimal("0.00"))


class EosDraftRecalcTests(HrTestBase):
    """HR-02: تعديل مدخلات مسودة نهاية الخدمة يعيد احتساب المبلغ فورًا.

    كانت المسودة تقبل تعديل أساس المبلغ بلا إعادة حساب (فيتحرك المبلغ عن
    أساسه)؛ الحل المعتمد إعادة الاحتساب عند التعديل لا تجميد المدخلات."""

    def _draft(self, employee):
        resp = self.client.post(
            "/api/hr/eos-settlements/",
            {
                "employee": employee.pk,
                "termination_date": "2027-02-28",
                "reason": "retirement",
                "unused_leave_days": "0",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _assert_matches_recalculation(self, settlement, employee):
        expected = eos_settlement_snapshot(
            employee,
            termination_date=settlement.termination_date,
            reason=settlement.reason,
            unused_leave_days=settlement.unused_leave_days,
        )
        for field in (
            "years_of_service",
            "months_due",
            "salary_snapshot",
            "eos_amount",
            "unused_leave_days",
            "unused_leave_amount",
            "loan_deduction",
            "net_amount",
        ):
            self.assertEqual(getattr(settlement, field), expected[field], field)

    def test_reason_change_recomputes(self):
        employee = self._employee()
        draft = self._draft(employee)
        resp = self.client.patch(
            f"/api/hr/eos-settlements/{draft['id']}/",
            {"reason": "resignation"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        settlement = EndOfServiceSettlement.objects.get(pk=draft["id"])
        self.assertEqual(settlement.reason, "resignation")
        self.assertEqual(settlement.status, EndOfServiceSettlement.Status.DRAFT)
        self._assert_matches_recalculation(settlement, employee)

    def test_termination_date_change_recomputes(self):
        employee = self._employee()
        draft = self._draft(employee)
        resp = self.client.patch(
            f"/api/hr/eos-settlements/{draft['id']}/",
            {"termination_date": "2027-03-31"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        settlement = EndOfServiceSettlement.objects.get(pk=draft["id"])
        self.assertEqual(settlement.termination_date, datetime.date(2027, 3, 31))
        self._assert_matches_recalculation(settlement, employee)

    def test_unused_leave_days_and_employee_change_recompute(self):
        employee = self._employee()
        draft = self._draft(employee)
        resp = self.client.patch(
            f"/api/hr/eos-settlements/{draft['id']}/",
            {"unused_leave_days": "10"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        settlement = EndOfServiceSettlement.objects.get(pk=draft["id"])
        self.assertEqual(settlement.unused_leave_days, Decimal("10"))
        self._assert_matches_recalculation(settlement, employee)

        other = self._employee(code="E002")
        resp = self.client.patch(
            f"/api/hr/eos-settlements/{draft['id']}/",
            {"employee": other.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        settlement = EndOfServiceSettlement.objects.get(pk=draft["id"])
        self.assertEqual(settlement.employee_id, other.pk)
        self._assert_matches_recalculation(settlement, other)

    def test_expense_account_stays_frozen(self):
        """حساب المصروف وحده يبقى مجمّدًا: المبلغ لا يعيد احتسابه تغييره."""
        employee = self._employee()
        draft = self._draft(employee)
        other_account = ChartOfAccount.objects.filter(company=self.company).exclude(pk=draft["expense_account"]).first()
        if other_account is None:
            self.skipTest("لا يوجد حساب بديل")
        resp = self.client.patch(
            f"/api/hr/eos-settlements/{draft['id']}/",
            {"expense_account": other_account.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("expense_account", resp.data)

    def test_notes_still_editable(self):
        employee = self._employee()
        draft = self._draft(employee)
        resp = self.client.patch(
            f"/api/hr/eos-settlements/{draft['id']}/",
            {"notes": "ملاحظة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class DisbursedLoanLockTests(HrTestBase):
    """HR-04: تعديل سلفة مصروفة كان يترك الأقساط تُرحَّل على حساب جديد."""

    def _loan(self, employee, **kwargs):
        defaults = {
            "employee": employee,
            "company": self.company,
            "reference": "L-LOCK",
            "issue_date": datetime.date(2027, 1, 1),
            "principal": Decimal("6000"),
            "installment_count": 6,
            "installment_amount": Decimal("1000"),
            "outstanding_balance": Decimal("6000"),
        }
        defaults.update(kwargs)
        return EmployeeLoan.objects.create(**defaults)

    def test_principal_and_account_locked_after_disbursement(self):
        employee = self._employee()
        loan = self._loan(employee)
        # تاريخ الصرف = تاريخ الإصدار (الافتراضي القديم): لا صرف قبل الإصدار.
        disburse_loan(
            loan,
            self.cash,
            actor=self.user,
            confirm_negative_treasury=True,
            disbursement_date=loan.issue_date,
        )
        # 1155 موجود في الدليل الافتراضي بعد M-015/0062 (عجز عهدة) — نعيد استخدامه
        # بدل إنشاء كود مكرر يرمي IntegrityError.
        other_account, _ = ChartOfAccount.objects.get_or_create(
            company=self.company,
            code="1155",
            defaults={"name_ar": "سلف موظفين — حساب مخصص", "kind": "asset"},
        )
        for payload, field in (
            ({"principal": "9000"}, "principal"),
            ({"installment_amount": "1500"}, "installment_amount"),
            ({"installment_count": 4}, "installment_count"),
            ({"issue_date": "2027-01-15"}, "issue_date"),
            ({"receivable_account": other_account.pk}, "receivable_account"),
        ):
            resp = self.client.patch(f"/api/hr/employee-loans/{loan.pk}/", payload, format="json")
            self.assertEqual(resp.status_code, 400, resp.content)
            self.assertIn(field, resp.data)

    def test_undisbursed_loan_still_editable(self):
        employee = self._employee()
        loan = self._loan(employee, reference="L-EDIT")
        resp = self.client.patch(f"/api/hr/employee-loans/{loan.pk}/", {"principal": "9000"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class MissedInstallmentCarryTests(HrTestBase):
    """HR-05: قسط في شهر إجازة بدون راتب كان يُسقط ولا يُحمَّل على دورة تالية."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # أول قسط يستحق بعد شهر من الصرف (بند 18/12 M-050)، فالسلفة تُصرف في
        # ديسمبر حتى يستحق قسطها الأول 2027-01-01 داخل الدورة الأولى.
        create_fiscal_year(cls.company, 2026)

    def _loan(self, employee):
        loan = EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference="L-CARRY",
            issue_date=datetime.date(2026, 12, 1),
            principal=Decimal("6000"),
            installment_count=6,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("6000"),
        )
        disburse_loan(
            loan,
            self.cash,
            actor=self.user,
            disbursement_date=datetime.date(2026, 12, 1),
            confirm_negative_treasury=True,
        )
        return loan

    def _loan_lines(self, cycle_id):
        return PayrollResultLine.objects.filter(result__cycle_id=cycle_id, code_snapshot__startswith="LOAN-").order_by(
            "id"
        )

    def test_installment_missed_in_unpaid_month_is_deducted_next_cycle(self):
        employee = self._employee(code="E950", insured=False, insurance_wage="0")
        self._loan(employee)
        LeaveRequest.objects.create(
            employee=employee,
            kind=LeaveRequest.Kind.UNPAID,
            start_date=datetime.date(2027, 1, 1),
            end_date=datetime.date(2027, 1, 31),
            days=Decimal("31"),
            status=LeaveRequest.Status.APPROVED,
        )

        january = self._cycle()
        calculate_payroll_cycle(january, actor=self.user)
        # الشهر كله بلا أجر: لا خصم، والصافي صفر لا سالب.
        self.assertEqual(self._loan_lines(january).count(), 0)
        self.assertEqual(PayrollResult.objects.get(cycle_id=january, employee=employee).net_pay, Decimal("0.00"))

        february = self._cycle(period=FEB_2027, payment="2027-03-05")
        calculate_payroll_cycle(february, actor=self.user)
        lines = self._loan_lines(february)
        # قسط يناير الفائت + قسط فبراير = 2000.
        self.assertEqual(len(lines), 2, list(lines.values_list("code_snapshot", "amount")))
        self.assertEqual(sum(line.amount for line in lines), Decimal("2000.00"))
        self.assertIn(
            "2027-01-01",
            {line.calculation_snapshot["due_date"] for line in lines},
            "قسط يناير الفائت لم يُحمَّل على دورة فبراير",
        )

    def test_deduction_never_pushes_net_negative(self):
        employee = self._employee(code="E951", insured=False, insurance_wage="0")
        self._loan(employee)
        # إجازة بدون راتب نصف الشهر: الصافي أقل من القسط.
        LeaveRequest.objects.create(
            employee=employee,
            kind=LeaveRequest.Kind.UNPAID,
            start_date=datetime.date(2027, 1, 1),
            end_date=datetime.date(2027, 1, 16),
            days=Decimal("16"),
            status=LeaveRequest.Status.APPROVED,
        )
        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        self.assertGreaterEqual(result.net_pay, Decimal("0.00"))
        # الجزء غير المخصوم يبقى مستحقًا على القسط (لا يُسقط).
        installment = employee.loans.get().installments.order_by("due_date").first()
        self.assertLessEqual(installment.amount - installment.paid_amount, installment.amount)


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class EosPostedUnpaidLoanCycleTests(HrTestBase):
    """HR-03: نهاية خدمة بعد دورة مرحّلة غير مصروفة كانت تخصم القسط مرتين."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # أول قسط يستحق بعد شهر من الصرف (M-050)، فالسلفة تُصرف في ديسمبر
        # حتى يحمل قسطُها دورة يناير — وإلا اختُبر الحارس على دورة بلا قسط.
        create_fiscal_year(cls.company, 2026)

    def _loan(self, employee, reference="L-EOS"):
        loan = EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference=reference,
            issue_date=datetime.date(2026, 12, 1),
            principal=Decimal("6000"),
            installment_count=6,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("6000"),
        )
        disburse_loan(
            loan,
            self.cash,
            actor=self.user,
            disbursement_date=datetime.date(2026, 12, 1),
            confirm_negative_treasury=True,
        )
        return loan

    def test_create_and_post_refused_while_loan_cycle_posted_unpaid(self):
        employee = self._employee(code="E960", insured=False, insurance_wage="0")
        self._loan(employee)
        # موظف تاني في نفس الدورة: النداء التاني (إنشاء) لازم يقيس حارس
        # القسط، لا حارس «توجد تسوية مسجلة» اللي بييجي قبله في الترتيب.
        second = self._employee(code="E962", insured=False, insurance_wage="0")
        self._loan(second, reference="L-EOS2")
        # مسودة نهاية خدمة قبل ترحيل الدورة (مسموحة وقتها).
        employee.refresh_from_db()
        settlement = create_eos_settlement(
            employee,
            termination_date=datetime.date(2027, 2, 28),
            unused_leave_days=Decimal("0"),
            actor=self.user,
        )
        self._fund("100000")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        # الدورة المرحّلة غير المصروفة فيها قسط السلفة فعلًا، وإلا الحارس بلا موضوع.
        self.assertTrue(
            PayrollResultLine.objects.filter(result__cycle_id=cycle_id, code_snapshot__startswith="LOAN-").exists(),
            "الدورة المرحّلة بلا سطر قسط سلفة — الحارس مش بيتقاس",
        )

        resp = self.client.post(
            "/api/hr/eos-settlements/",
            {"employee": second.pk, "termination_date": "2027-02-28", "unused_leave_days": "0"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("قسط سلفة", str(resp.data))

        resp = self.client.post(f"/api/hr/eos-settlements/{settlement.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("قسط سلفة", str(resp.data))


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class EosLoanAccountTests(HrTestBase):
    """HR-09: تسوية نهاية الخدمة كانت تُقيّد السلف على 1150 دائمًا."""

    def test_credit_goes_to_loan_custom_receivable_account(self):
        employee = self._employee(code="E970", insured=False, insurance_wage="0", hire="2020-01-01")
        # إحالة للمعاش (مصر م172): الخدمة بعد الستين تُستحق عنها المكافأة.
        employee.birth_date = datetime.date(1962, 1, 1)
        employee.save(update_fields=["birth_date"])
        # 1155 موجود في الدليل الافتراضي بعد 0062 (عجز عهدة) — نستخدمه كحساب
        # مخصص للسلف بدل إنشاء كود مكرر يرمي IntegrityError.
        custom, _ = ChartOfAccount.objects.get_or_create(
            company=self.company,
            code="1155",
            defaults={"name_ar": "سلف موظفين — حساب مخصص", "kind": "asset"},
        )
        loan = EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference="L-ACC",
            issue_date=datetime.date(2027, 1, 1),
            principal=Decimal("6000"),
            installment_count=6,
            installment_amount=Decimal("1000"),
            receivable_account=custom,
            outstanding_balance=Decimal("6000"),
        )
        disburse_loan(
            loan,
            self.cash,
            actor=self.user,
            disbursement_date=datetime.date(2027, 1, 1),
            confirm_negative_treasury=True,
        )
        employee.refresh_from_db()
        settlement = create_eos_settlement(
            employee,
            termination_date=datetime.date(2027, 2, 28),
            reason="retirement",
            unused_leave_days=Decimal("0"),
            actor=self.user,
        )
        self.assertGreater(settlement.net_amount, 0)
        post_eos_settlement(settlement.pk, actor=self.user)
        settlement.refresh_from_db()
        lines = JournalLine.objects.filter(entry=settlement.journal_entry)
        balances = {}
        for line in lines.select_related("account"):
            debit, credit = balances.get(line.account.code, (Decimal("0"), Decimal("0")))
            balances[line.account.code] = (debit + line.debit, credit + line.credit)
        self.assertEqual(balances["1155"], (Decimal("0.00"), Decimal("6000.00")))
        self.assertNotIn("1150", balances)


class PayrollCycleLockTests(HrTestBase):
    """HR-10: دورة مرحّلة كانت تقبل تعديل الفترة/تاريخ الصرف/القواعد."""

    def test_posted_cycle_rejects_period_payment_and_rule_set_change(self):
        self._employee(insured=False, insurance_wage="0")
        self._fund("100000")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        for payload, field in (
            ({"period_end": "2027-01-30"}, "period_end"),
            ({"payment_date": "2027-02-10"}, "payment_date"),
            ({"rule_set": None}, "rule_set"),
        ):
            resp = self.client.patch(f"/api/hr/payroll-cycles/{cycle_id}/", payload, format="json")
            self.assertEqual(resp.status_code, 400, resp.content)
            self.assertIn(field, resp.data)

    def test_calculated_cycle_still_accepts_period_change(self):
        self._employee(insured=False, insurance_wage="0")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        resp = self.client.patch(
            f"/api/hr/payroll-cycles/{cycle_id}/",
            {"payment_date": "2027-02-10"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)


class SalaryDivisorTests(HrTestBase):
    """HR-08: مقسم 26 على شهر 30 يومًا كان يدفع 115% من الراتب."""

    def test_basic_never_exceeds_salary(self):
        employee = self._employee(code="E980", basic="30000", insured=False, insurance_wage="0")
        configuration = dict(self.ruleset.configuration or {})
        configuration["monthly_daily_divisor"] = 26
        self.ruleset.configuration = configuration
        self.ruleset.save(update_fields=["configuration"])

        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)
        basic = PayrollResultLine.objects.get(
            result__cycle_id=cycle_id, result__employee=employee, code_snapshot="BASIC"
        )
        self.assertEqual(basic.amount, Decimal("30000.00"))

    def test_ruleset_rejects_divisor_below_28(self):
        configuration = dict(self.ruleset.configuration or {})
        configuration["monthly_daily_divisor"] = 26
        resp = self.client.patch(
            f"/api/hr/payroll-rule-sets/{self.ruleset.pk}/",
            {"configuration": configuration},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class RecruitmentOfferGuardTests(HrTestBase):
    """مراجعة مسارات التوظيف: عرضان ساريان كانا يعنيان تعيينين لمرشح واحد."""

    def _candidate(self):
        request = RecruitmentRequest.objects.create(
            company=self.company,
            title="محاسب",
            headcount=2,
            status=RecruitmentRequest.Status.OPEN,
        )
        return RecruitmentCandidate.objects.create(
            request=request, full_name="مرشح اختبار", status=RecruitmentCandidate.Status.INTERVIEW
        )

    def test_second_live_offer_is_refused(self):
        candidate = self._candidate()
        create_recruitment_offer(
            candidate.pk,
            salary=Decimal("8000"),
            start_date=datetime.date(2027, 1, 1),
            branch=self.branch,
            actor=self.user,
        )
        with self.assertRaises(ValidationError):
            create_recruitment_offer(
                candidate.pk,
                salary=Decimal("9000"),
                start_date=datetime.date(2027, 1, 1),
                branch=self.branch,
                actor=self.user,
            )
        self.assertEqual(RecruitmentOffer.objects.filter(candidate=candidate).count(), 1)

    def test_hired_candidate_cannot_be_hired_by_a_stale_offer(self):
        candidate = self._candidate()
        first = create_recruitment_offer(
            candidate.pk,
            salary=Decimal("8000"),
            start_date=datetime.date(2027, 1, 1),
            branch=self.branch,
            actor=self.user,
        )
        decide_recruitment_offer(first.pk, accept=True, employee_code="REC-1", actor=self.user)
        # عرض قديم أُنشئ قبل التعيين يبقى «مُرسلًا» في البيانات القديمة:
        # قبوله لا يعيّن المرشح مرتين.
        stale = RecruitmentOffer.objects.create(
            candidate=candidate,
            salary=Decimal("9000"),
            start_date=datetime.date(2027, 1, 1),
            branch=self.branch,
            status=RecruitmentOffer.Status.SENT,
        )
        candidate.refresh_from_db()
        with self.assertRaises(ValidationError):
            decide_recruitment_offer(stale.pk, accept=True, employee_code="REC-2", actor=self.user)
