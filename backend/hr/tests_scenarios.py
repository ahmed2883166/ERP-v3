"""سيناريوهات HR: نهاية خدمة متراكمة، سلف جزئية، صرف متعدد الفروع،
تسويات التزام جزئية، ومطابقة مجاميع المرتبات مع القيود."""

import datetime
from decimal import Decimal

from accounting.models import JournalLine
from core.models import Branch
from hr.models import EmployeeLoan, LeaveRequest, PayrollCycle
from hr.services import accumulated_annual_leave, available_liability_balance, disburse_loan
from hr.tests import HrTestBase, baseline_weekday


class HrScenarioTests(HrTestBase):
    def test_eos_accumulated_leave_multi_year_bug013(self):
        emp = self._employee(code="E001", basic="30000", hire="2022-01-01")
        # الإجازة خمسة أيام بلا جمعة في وسطها: خط الأساس كان سبتًا 2025-03-01
        # إلى أربعاء 2025-03-05 (خمسة أيام عمل كلها)، والنقل السنوي وحده
        # كان يُدخل الجمعة فيُسقط يومًا من الرصيد المستخدم.
        leave_start = baseline_weekday(datetime.date(2025, 3, 1))
        LeaveRequest.objects.create(
            employee=emp,
            kind="annual",
            start_date=leave_start,
            end_date=leave_start + datetime.timedelta(days=4),
            days=Decimal("5"),
            status=LeaveRequest.Status.APPROVED,
        )
        # سنتا خدمة × 21 − 5 مستخدمة = 37 يومًا متراكمًا.
        self.assertEqual(
            accumulated_annual_leave(emp, end_date=datetime.date(2024, 1, 1)),
            Decimal("37.00"),
        )
        resp = self.client.post(
            "/api/hr/eos-settlements/",
            {"employee": emp.pk, "termination_date": "2024-01-01", "reason": "resignation"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["unused_leave_days"]), Decimal("37.00"))
        self.assertEqual(Decimal(resp.data["unused_leave_amount"]), Decimal("37000.00"))

    def test_eos_partially_paid_loan_then_reverse_restores(self):
        emp = self._employee(code="E001", basic="30000", hire="2022-01-01")
        emp.birth_date = datetime.date(1962, 1, 1)  # تقاعد بعد الستين: مكافأة م172
        emp.save(update_fields=["birth_date"])
        self._fund("500000")
        loan = EmployeeLoan.objects.create(
            employee=emp,
            company=self.company,
            reference="L-PART",
            issue_date=datetime.date(2024, 12, 1),
            principal=Decimal("6000"),
            installment_count=6,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("4000"),  # قسطان سُددا جزئيًا قبل التسوية
        )
        disburse_loan(loan, self.cash, actor=self.user, confirm_negative_treasury=True)
        loan.refresh_from_db()
        # الصرف لا يعيد الرصيد لأصل السلفة إن كان مسجلًا جزئيًا؟ نثبّت المتبقي.
        EmployeeLoan.objects.filter(pk=loan.pk).update(outstanding_balance=Decimal("4000"))
        resp = self.client.post(
            "/api/hr/eos-settlements/",
            {
                "employee": emp.pk,
                "termination_date": "2025-01-01",
                "reason": "retirement",
                "unused_leave_days": "0",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["loan_deduction"]), Decimal("4000.00"))
        sid = resp.data["id"]
        for action in ("post",):
            resp = self.client.post(f"/api/hr/eos-settlements/{sid}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_balance, Decimal("0.00"))
        resp = self.client.post(f"/api/hr/eos-settlements/{sid}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_balance, Decimal("4000.00"))
        emp.refresh_from_db()
        self.assertEqual(emp.status, "active")

    def test_multi_branch_payroll_one_treasury_reverse_pay_and_posting(self):
        branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self._employee(code="E001", basic="10000", insurance_wage="10000")
        third = self._employee(code="E002", basic="10000", insurance_wage="10000")
        third.branch = branch2
        third.save(update_fields=("branch",))
        cycle_id = self._cycle()
        cycle = self._run_cycle_to(cycle_id, "posted")
        net_total = sum((r.net_pay for r in cycle.results.all()), Decimal("0"))
        self._fund("100000")
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/",
            {"treasury_account": self.cash.pk, "payment_date": str(PayrollCycle.objects.get(pk=cycle_id).payment_date)},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["payments"]), 2)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100000") - net_total)
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/reverse_payment/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100000"))
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/reverse_posting/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        cycle.refresh_from_db()
        self.assertEqual(cycle.status, PayrollCycle.Status.APPROVED)
        self.assertEqual(available_liability_balance(self.company), Decimal("0.00"))

    def test_partial_liability_settlements_reverse_one_only(self):
        self._employee()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        available = available_liability_balance(self.company)
        self._fund("100000")
        ids = []
        for amount in ("5000", "3000"):
            # تسويتان جزئيتان بلا ربط بالدورة: ربط تسوية بدورة مرحّلة وغير
            # مصروفة مرفوض (HR-01) — صرفها من شاشة الدورة يصرف الصافي نفسه.
            resp = self.client.post(
                "/api/hr/payroll-liability-settlements/",
                {
                    "treasury_account": self.cash.pk,
                    "amount": amount,
                    "settlement_date": "2025-02-06",
                },
                format="json",
            )
            self.assertEqual(resp.status_code, 201, resp.content)
            ids.append(resp.data["id"])
        self.assertEqual(available_liability_balance(self.company), available - Decimal("8000"))
        resp = self.client.post(f"/api/hr/payroll-liability-settlements/{ids[0]}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        # عكس الأولى لا يؤثر على الثانية.
        self.assertEqual(available_liability_balance(self.company), available - Decimal("3000"))

    def test_payroll_totals_match_journals_and_payables(self):
        self._employee(code="E001", basic="30000", insurance_wage="30000")
        self._employee(code="E002", basic="20000", insurance_wage="20000")
        cycle_id = self._cycle()
        cycle = self._run_cycle_to(cycle_id, "posted")
        results = list(cycle.results.all())
        net_total = sum((r.net_pay for r in results), Decimal("0"))
        self.assertEqual(available_liability_balance(self.company), net_total)
        lines = JournalLine.objects.filter(entry__source_type="payroll", entry__source_id=str(cycle.pk))
        debit = sum((line.debit for line in lines), Decimal("0"))
        credit = sum((line.credit for line in lines), Decimal("0"))
        self.assertEqual(debit, credit)
        by_code = {}
        for line in lines.select_related("account"):
            by_code[line.account.code] = by_code.get(line.account.code, Decimal("0")) + line.debit - line.credit
        # مصروف المرتبات + حصة صاحب العمل مدين، والالتزامات دائن.
        self.assertGreater(by_code.get("6200", Decimal("0")), Decimal("0"))
        self.assertEqual(-by_code.get("2200", Decimal("0")), net_total)

    def test_payroll_repay_after_payment_reversal(self):
        self._employee()
        cycle_id = self._cycle()
        cycle = self._run_cycle_to(cycle_id, "posted")
        net_total = sum((r.net_pay for r in cycle.results.all()), Decimal("0"))
        self._fund("100000")
        for action, body in (
            ("pay", {"treasury_account": self.cash.pk}),
            ("reverse_payment", {}),
            ("pay", {"treasury_account": self.cash.pk}),
        ):
            resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/{action}/", body, format="json")
            self.assertEqual(resp.status_code, 200, (action, resp.content))
        cycle.refresh_from_db()
        self.assertEqual(cycle.status, PayrollCycle.Status.PAID)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100000") - net_total)
        # صرف ثانٍ بلا عكس ما زال مرفوضًا (الدورة مدفوعة).
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/",
            {"treasury_account": self.cash.pk, "payment_date": str(PayrollCycle.objects.get(pk=cycle_id).payment_date)},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
