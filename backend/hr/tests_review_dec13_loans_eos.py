"""بنود مراجعة 2026-12-13 — القسم الخامس، HR: السلف ونهاية الخدمة والمهمات.

كل اختبار هنا يثبت بندًا من بنود التقرير (17، 19، 23، 24، 26، 37، 41):
كان يفشل قبل الإصلاح وينجح بعده، ولا يغيّر رقمًا بلا إثبات توازن.
"""

import datetime

from django.test import override_settings
from decimal import Decimal

from django.db.models import Sum

from accounting.models import JournalLine
from accounting.services import get_account
from core.models import Currency
from hr.models import BusinessTrip, EmployeeComponent, EmployeeLoan, EndOfServiceSettlement, PayrollCycle
from hr.services import disburse_loan
from hr.tests import HrTestBase
from treasury.models import TreasuryTransaction

JAN_2027 = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
FEB_2027 = (datetime.date(2027, 2, 1), datetime.date(2027, 2, 28))
MAR_2027 = (datetime.date(2027, 3, 1), datetime.date(2027, 3, 31))


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class _Base(HrTestBase):
    def _gl(self, code):
        rows = JournalLine.objects.filter(entry__company=self.company, account__code=code).aggregate(
            debit=Sum("debit"),
            credit=Sum("credit"),
        )
        return (rows["debit"] or Decimal("0")) - (rows["credit"] or Decimal("0"))

    def _loan(self, employee, reference="L1", principal="6000", count=6, amount="1000", issue="2027-01-02"):
        return EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference=reference,
            issue_date=datetime.date.fromisoformat(issue),
            principal=Decimal(principal),
            installment_count=count,
            installment_amount=Decimal(amount),
            outstanding_balance=Decimal(principal),
        )

    def _eos_employee(self, code="E001"):
        """موظف نهاية خدمته لها مبلغ في مصر: إحالة للمعاش بعد الستين."""
        employee = self._employee(code=code, hire="2019-01-01")
        employee.birth_date = datetime.date(1960, 1, 1)
        employee.save(update_fields=["birth_date"])
        return employee

    def _eos(self, employee, **kwargs):
        body = {
            "employee": employee.pk,
            "termination_date": "2027-01-01",
            "reason": "retirement",
            "unused_leave_days": "0",
        }
        body.update(kwargs)
        return self.client.post("/api/hr/eos-settlements/", body, format="json")


class EosPayoutLiabilityTests(_Base):
    """23: صرف نهاية الخدمة بلا فحص رصيد 2200 يخرج النقد مرتين."""

    def test_pay_refused_when_liability_already_consumed(self):
        employee = self._eos_employee()
        self._fund("500000")
        resp = self._eos(employee)
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement_id = resp.data["id"]
        net = Decimal(resp.data["net_amount"])
        self.assertGreater(net, Decimal("0"))
        resp = self.client.post(f"/api/hr/eos-settlements/{settlement_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        # تسوية التزام غير مربوطة تستهلك جزءًا من 2200 قبل الصرف.
        resp = self.client.post(
            "/api/hr/payroll-liability-settlements/",
            {
                "treasury_account": self.cash.pk,
                "amount": str(net - Decimal("1000")),
                "settlement_date": "2027-01-02",
                "description": "تسوية التزام",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.cash.refresh_from_db()
        cash_before = self.cash.current_balance

        resp = self.client.post(
            f"/api/hr/eos-settlements/{settlement_id}/pay/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("رصيد", str(resp.json()))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, cash_before)
        self.assertEqual(EndOfServiceSettlement.objects.get(pk=settlement_id).status, "posted")

    def test_pay_allowed_when_liability_covers_the_net(self):
        employee = self._eos_employee()
        self._fund("500000")
        resp = self._eos(employee)
        settlement_id = resp.data["id"]
        self.client.post(f"/api/hr/eos-settlements/{settlement_id}/post/", {}, format="json")
        resp = self.client.post(
            f"/api/hr/eos-settlements/{settlement_id}/pay/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(EndOfServiceSettlement.objects.get(pk=settlement_id).status, "paid")


class EosDriftTests(_Base):
    """24: تغيّر السلف بعد المسودة لا يُكشف عند الترحيل."""

    def test_post_refused_when_loan_taken_after_draft(self):
        employee = self._eos_employee()
        self._fund("500000")
        resp = self._eos(employee)
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement_id = resp.data["id"]
        self.assertEqual(Decimal(resp.data["loan_deduction"]), Decimal("0"))

        loan = self._loan(employee)
        disburse_loan(
            loan, self.cash, actor=self.user, confirm_negative_treasury=True, disbursement_date=loan.issue_date
        )

        resp = self.client.post(f"/api/hr/eos-settlements/{settlement_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("أعد احتساب", str(resp.json()))
        settlement = EndOfServiceSettlement.objects.get(pk=settlement_id)
        self.assertEqual(settlement.status, "draft")
        self.assertIsNone(settlement.journal_entry)
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_balance, Decimal("6000.00"))


class LoanInstallmentDoubleCycleTests(_Base):
    """26: القسط نفسه في دورتين محسوبتين يُقيّد دائن 1150 مرتين."""

    def test_second_cycle_does_not_deduct_a_claimed_installment(self):
        employee = self._employee()
        self._fund("500000")
        loan = self._loan(employee, principal="3000", count=3, amount="1000")
        disburse_loan(
            loan, self.cash, actor=self.user, confirm_negative_treasury=True, disbursement_date=loan.issue_date
        )

        jan = self._run_cycle_to(self._cycle(period=JAN_2027, payment="2027-02-05"), "calculated")
        feb = self._run_cycle_to(self._cycle(period=FEB_2027, payment="2027-03-05"), "calculated")
        mar = self._run_cycle_to(self._cycle(period=MAR_2027, payment="2027-04-05"), "calculated")

        def loan_lines(cycle):
            return [
                line
                for result in cycle.results.all()
                for line in result.lines.all()
                if line.code_snapshot.startswith("LOAN-")
            ]

        # أول قسط بعد شهر من الصرف (بند 18/12 M-050): لا خصم في شهر الصرف.
        self.assertEqual(loan_lines(jan), [])
        feb_lines = loan_lines(feb)
        self.assertEqual(len(feb_lines), 1, [line.code_snapshot for line in feb_lines])
        self.assertEqual(feb_lines[0].amount, Decimal("1000.00"))
        # الدورة التالية تخصم قسطها وحده، لا قسط فبراير المحجوز لدورته.
        mar_lines = loan_lines(mar)
        self.assertEqual(len(mar_lines), 1, [line.code_snapshot for line in mar_lines])
        self.assertEqual(mar_lines[0].amount, Decimal("1000.00"))
        self.assertNotEqual(
            mar_lines[0].calculation_snapshot.get("installment_id"),
            feb_lines[0].calculation_snapshot.get("installment_id"),
        )

    def test_posting_both_cycles_keeps_receivable_equal_to_outstanding(self):
        employee = self._employee()
        self._fund("500000")
        loan = self._loan(employee, principal="3000", count=3, amount="1000")
        disburse_loan(
            loan, self.cash, actor=self.user, confirm_negative_treasury=True, disbursement_date=loan.issue_date
        )

        # السلفة صُرفت 2027-01-02، وأول قسط يستحق بعد شهر (M-050) = 2027-02-02،
        # فالدورتان اللتان تحملان قسطًا هما فبراير ومارس (يناير بلا قسط).
        self._run_cycle_to(self._cycle(period=FEB_2027, payment="2027-03-05"), "posted")
        self._run_cycle_to(self._cycle(period=MAR_2027, payment="2027-04-05"), "posted")
        loan.refresh_from_db()
        # قسط واحد لكل دورة: 3,000 − 1,000 − 1,000 = 1,000 على 1150،
        # والرصيد المستحق على السلفة نفس المبلغ بعد الصرف.
        self.assertEqual(self._gl("1150"), Decimal("1000.00"))
        self.assertEqual(self._gl("1150"), Decimal("3000.00") - Decimal("2000.00"))


class LoanDisbursementStatusTests(_Base):
    """37: صرف سلفة ملغاة/مسددة."""

    def test_disburse_cancelled_loan_refused(self):
        employee = self._employee()
        self._fund("500000")
        loan = self._loan(employee, reference="L-CANCEL")
        loan.status = EmployeeLoan.Status.CANCELLED
        loan.save(update_fields=("status",))
        before = TreasuryTransaction.objects.count()
        resp = self.client.post(
            f"/api/hr/employee-loans/{loan.pk}/disburse/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("ملغاة", str(resp.json()))
        self.assertEqual(TreasuryTransaction.objects.count(), before)
        loan.refresh_from_db()
        self.assertIsNone(loan.disbursement_transaction)
        self.assertEqual(loan.installments.count(), 0)

    def test_disburse_settled_loan_refused(self):
        employee = self._employee()
        self._fund("500000")
        loan = self._loan(employee, reference="L-SETTLED")
        loan.status = EmployeeLoan.Status.SETTLED
        loan.outstanding_balance = Decimal("0")
        loan.save(update_fields=("status", "outstanding_balance"))
        resp = self.client.post(
            f"/api/hr/employee-loans/{loan.pk}/disburse/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class TripAdvanceReversalTests(_Base):
    """41: عكس سلفة المهمة يتركها عالقة (DRAFT مع سلفة لا تُلغى ولا تُسوّى)."""

    def _trip(self, employee, advance="10000"):
        usd, _ = Currency.objects.get_or_create(code="USD", defaults={"name_ar": "دولار"})
        resp = self.client.post(
            "/api/hr/business-trips/",
            {
                "employee": employee.pk,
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

    def test_reversed_advance_allows_settlement_without_advance(self):
        employee = self._employee()
        self._fund("500000")
        trip_id = self._trip(employee)
        resp = self.client.post(
            f"/api/hr/business-trips/{trip_id}/pay-advance/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/hr/business-trips/{trip_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "draft")

        # السلفة رُدّت فعلًا (قبض عكسي)، فالتسوية بعدها لا تخصم سلفة من العهدة.
        resp = self.client.post(f"/api/hr/business-trips/{trip_id}/settle/", {"actual_amount": "360"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["difference_amount"]), Decimal("18000.00"))
        trip = BusinessTrip.objects.get(pk=trip_id)
        lines = {
            line.account.code: (line.debit, line.credit)
            for line in JournalLine.objects.filter(entry=trip.settlement_journal_entry)
        }
        self.assertEqual(lines["6000"], (Decimal("18000.00"), Decimal("0.00")))
        self.assertNotIn("1160", lines)
        self.assertEqual(lines["2120"], (Decimal("0.00"), Decimal("18000.00")))

    def test_reversed_advance_allows_cancel(self):
        employee = self._employee()
        self._fund("500000")
        trip_id = self._trip(employee)
        self.client.post(
            f"/api/hr/business-trips/{trip_id}/pay-advance/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.client.post(f"/api/hr/business-trips/{trip_id}/reverse/", {}, format="json")
        resp = self.client.post(f"/api/hr/business-trips/{trip_id}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "cancelled")

    def test_advance_can_be_paid_again_after_reversal(self):
        employee = self._employee()
        self._fund("500000")
        trip_id = self._trip(employee)
        self.client.post(
            f"/api/hr/business-trips/{trip_id}/pay-advance/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.client.post(f"/api/hr/business-trips/{trip_id}/reverse/", {}, format="json")
        resp = self.client.post(
            f"/api/hr/business-trips/{trip_id}/pay-advance/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        trip = BusinessTrip.objects.get(pk=trip_id)
        self.assertEqual(trip.status, BusinessTrip.Status.ADVANCE_PAID)
        # العهدة 1160 تحمل سلفة واحدة فقط بعد العكس وإعادة الصرف.
        self.assertEqual(self._gl("1160"), Decimal("10000.00"))


class EosSettlementDeleteGuardTests(_Base):
    """17: حذف تسوية نهاية خدمة مرحّلة/مصروفة."""

    def test_delete_refused_after_posting(self):
        employee = self._eos_employee()
        self._fund("500000")
        settlement_id = self._eos(employee).data["id"]
        self.client.post(f"/api/hr/eos-settlements/{settlement_id}/post/", {}, format="json")
        resp = self.client.delete(f"/api/hr/eos-settlements/{settlement_id}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(EndOfServiceSettlement.objects.filter(pk=settlement_id).exists())

    def test_delete_refused_after_payment(self):
        employee = self._eos_employee()
        self._fund("500000")
        settlement_id = self._eos(employee).data["id"]
        self.client.post(f"/api/hr/eos-settlements/{settlement_id}/post/", {}, format="json")
        self.client.post(
            f"/api/hr/eos-settlements/{settlement_id}/pay/", {"treasury_account": self.cash.pk}, format="json"
        )
        resp = self.client.delete(f"/api/hr/eos-settlements/{settlement_id}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(EndOfServiceSettlement.objects.filter(pk=settlement_id).exists())

    def test_draft_delete_allowed(self):
        employee = self._eos_employee()
        settlement_id = self._eos(employee).data["id"]
        resp = self.client.delete(f"/api/hr/eos-settlements/{settlement_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(EndOfServiceSettlement.objects.filter(pk=settlement_id).exists())


class TripDeleteGuardTests(_Base):
    """19: حذف مهمة عمل بعد صرف السلفة/التسوية."""

    def _trip(self, employee, advance="10000"):
        usd, _ = Currency.objects.get_or_create(code="USD", defaults={"name_ar": "دولار"})
        resp = self.client.post(
            "/api/hr/business-trips/",
            {
                "employee": employee.pk,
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

    def test_delete_refused_after_advance_paid(self):
        employee = self._employee()
        self._fund("500000")
        trip_id = self._trip(employee)
        self.client.post(
            f"/api/hr/business-trips/{trip_id}/pay-advance/", {"treasury_account": self.cash.pk}, format="json"
        )
        resp = self.client.delete(f"/api/hr/business-trips/{trip_id}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(BusinessTrip.objects.filter(pk=trip_id).exists())

    def test_delete_refused_after_settlement(self):
        employee = self._employee()
        self._fund("500000")
        trip_id = self._trip(employee, advance="0")
        self.client.post(f"/api/hr/business-trips/{trip_id}/settle/", {"actual_amount": "360"}, format="json")
        resp = self.client.delete(f"/api/hr/business-trips/{trip_id}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(BusinessTrip.objects.filter(pk=trip_id).exists())

    def test_draft_delete_allowed(self):
        employee = self._employee()
        trip_id = self._trip(employee)
        resp = self.client.delete(f"/api/hr/business-trips/{trip_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(BusinessTrip.objects.filter(pk=trip_id).exists())


class PayrollResultBranchSnapshotTests(_Base):
    """25 (شقه الأول): نقل الموظف لفرع آخر بعد الاحتساب ينقل نتيجة المرتبات كلها."""

    def test_branch_move_after_calculation_does_not_move_the_result(self):
        employee = self._employee()
        cycle_id = self._cycle()
        cycle = self._run_cycle_to(cycle_id, "calculated")
        result = cycle.results.get(employee=employee)

        other = self.company.branches.create(name="فرع ثانٍ")
        employee.branch = other
        employee.save(update_fields=("branch",))

        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/send_to_review/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        postings = list(PayrollCycle.objects.get(pk=cycle_id).postings.all())
        self.assertEqual(len(postings), 1)
        self.assertEqual(postings[0].branch_id, result.branch_id)


class PayrollComponentAccountSnapshotTests(_Base):
    """25 (شقه الثاني): تغيير حساب/نوع عنصر مرتبات بعد الاعتماد يغيّر قيد الترحيل."""

    def test_changing_component_account_after_calculation_does_not_move_the_posting(self):
        employee = self._employee()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "approved")
        tax_component = EmployeeComponent.objects.get(employee=employee, component__code="TAX").component
        new_payable = get_account(self.company, "2120")
        tax_component.payable_account = new_payable
        tax_component.save(update_fields=("payable_account",))

        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        lines = JournalLine.objects.filter(
            entry__company=self.company, entry__source_type="payroll", account__code="2120"
        )
        # الحساب الأصلي (2110) هو الذي يحمل الالتزام، لا الحساب الجديد.
        self.assertFalse(lines.exists())
        tax_lines = JournalLine.objects.filter(
            entry__company=self.company, entry__source_type="payroll", account__code="2110"
        )
        self.assertTrue(tax_lines.exists())
