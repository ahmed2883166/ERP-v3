"""مطابقة مرتبات HR كاملة: حضور + إضافي + جمعة + قسط سلفة + نهاية خدمة.

السيناريو يثبت أن قيود المرتبات ونهاية الخدمة تنتهي بميزان مراجعة
متوازن، وأن حسابات المستحقات (2200 مرتبات، 2110 ضريبة، 2210 تأمينات)
وسلف الموظفين (1150) تصفّر بعد الصرف والتسوية، وأن رصيد الخزينة
التشغيلي يطابق حساب النقدية في الأستاذ (1000).
"""

import datetime

from django.test import override_settings
from decimal import Decimal

from accounting.services import get_account, trial_balance
from core.services import create_fiscal_year
from hr.models import (
    AttendanceRecord,
    EmployeeComponent,
    EmployeeLoan,
    PayrollComponent,
)
from hr.services import available_liability_balance, disburse_loan
from hr.tests import HrTestBase
from treasury.models import TreasuryTransaction
from treasury.services import post_treasury_transaction

AS_OF = datetime.date(2027, 12, 31)


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class PayrollReconciliationTests(HrTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # السلفة تُصرف في ديسمبر: أول قسط يستحق بعد شهر من الصرف (بند 18/12
        # M-050)، فيقع 2027-01-05 داخل دورة يناير التي يطابقها الاختبار.
        create_fiscal_year(cls.company, 2026)

    def _gl(self, code):
        tb = trial_balance(self.company, date_to=AS_OF)
        for row in tb["rows"]:
            if row["code"] == code:
                return row["balance"]
        return Decimal("0")

    def _assert_tb_balanced(self):
        tb = trial_balance(self.company, date_to=AS_OF)
        self.assertEqual(tb["totals"]["debit"], tb["totals"]["credit"])
        return tb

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

    def test_attendance_overtime_loan_eos_reconcile_to_trial_balance(self):
        emp = self._employee(code="E001", basic="30000", insurance_wage="30000", hire="2026-01-01")
        # مولود 1966: خدمته كلها بعد الستين، فمكافأة التقاعد (م172 قانون
        # 14/2025) موجبة — الاستقالة المصرية لا مكافأة قانونية لها.
        emp.birth_date = datetime.date(1966, 1, 1)
        emp.save(update_fields=["birth_date"])
        self._fund("500000")
        self._assign(emp, "OT", PayrollComponent.Method.PER_HOUR, "100")
        self._assign(emp, "FRI", PayrollComponent.Method.FRIDAY_DOUBLE_DAY, "0")
        # حضور فعلي: إثنين بإضافي ساعتين، وجمعة بإضافي ساعة وعمل جمعة.
        AttendanceRecord.objects.create(
            employee=emp,
            work_date=datetime.date(2027, 1, 4),
            status=AttendanceRecord.Status.PRESENT,
            overtime_hours=Decimal("2"),
        )
        AttendanceRecord.objects.create(
            employee=emp,
            work_date=datetime.date(2027, 1, 8),
            status=AttendanceRecord.Status.PRESENT,
            overtime_hours=Decimal("1"),
            friday_worked=True,
        )
        # سلفة 6,000 على 6 أقساط × 1,000 — تُصرف 2026-12-05، فأول قسط
        # مستحق 2027-01-05 (بعد شهر من الصرف) داخل دورة يناير.
        loan = EmployeeLoan.objects.create(
            employee=emp,
            company=self.company,
            reference="L-REC",
            issue_date=datetime.date(2026, 12, 5),
            principal=Decimal("6000"),
            installment_count=6,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("6000"),
        )
        # تاريخ الصرف = تاريخ الإصدار: القاعدة تمنع الصرف قبله، والأقساط
        # تبدأ بعد شهر من الصرف (أول قسط 2027-01-05).
        # الصرف يسبق تمويل الصندوق (المؤرخ 2027-01-01)، فيُسمح برصيد سالب مؤقت.
        disburse_loan(
            loan,
            self.cash,
            actor=self.user,
            disbursement_date=loan.issue_date,
            confirm_negative_treasury=True,
        )
        self.assertEqual(self._gl("1150"), Decimal("6000.00"))

        cycle_id = self._cycle()
        cycle = self._run_cycle_to(cycle_id, "posted")
        result = cycle.results.get(employee=emp)
        lines = {line.code_snapshot: line.amount for line in result.lines.all()}
        self.assertEqual(lines["OT"], Decimal("300.00"))  # 3 ساعات × 100
        self.assertEqual(lines["FRI"], Decimal("2000.00"))  # ضعف يومية 30,000/30
        loan_lines = [amount for code, amount in lines.items() if code.startswith("LOAN-")]
        self.assertEqual(loan_lines, [Decimal("1000.00")])
        # الاستحقاقات = الأساسي + الإضافي + الجمعة؛ والصافي = الاستحقاقات − الاستقطاعات.
        self.assertEqual(result.earnings_total, Decimal("32300.00"))
        self.assertEqual(result.net_pay, result.earnings_total - result.employee_deductions_total)
        # قيود المرتبات تطابق النتيجة: مصروف 6200 بالاستحقاقات،
        # 6210 بحصة صاحب العمل، 2200 بالصافي، وقسط السلفة خفّض 1150.
        self.assertEqual(self._gl("6200"), result.earnings_total)
        self.assertEqual(self._gl("6210"), result.employer_share_total)
        self.assertEqual(self._gl("2200"), -result.net_pay)
        self.assertEqual(available_liability_balance(self.company), result.net_pay)
        self.assertEqual(self._gl("1150"), Decimal("5000.00"))
        tax_due = -self._gl("2110")
        insurance_due = -self._gl("2210")
        self.assertGreater(tax_due, Decimal("0"))
        self.assertGreater(insurance_due, Decimal("0"))
        # استقطاعات الموظف = ضريبة + تأمين موظف + قسط سلفة،
        # و2210 يجمع حصة الموظف وصاحب العمل.
        self.assertEqual(
            result.employee_deductions_total,
            tax_due + (insurance_due - result.employer_share_total) + Decimal("1000.00"),
        )
        self._assert_tb_balanced()

        # صرف المرتبات يصفّر 2200، وتسوية الضريبة والتأمينات من الخزينة
        # تصفّر 2110 و2210.
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/",
            {"treasury_account": self.cash.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._gl("2200"), Decimal("0.00"))
        # عند الصرف يُعلَّم القسط مدفوعًا وينخفض رصيد السلفة الفرعي
        # ليطابق 1150 في الأستاذ.
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_balance, Decimal("5000.00"))
        self.assertEqual(loan.outstanding_balance, self._gl("1150"))
        for code, amount in (("2110", tax_due), ("2210", insurance_due)):
            post_treasury_transaction(
                company=self.company,
                treasury_account=self.cash,
                kind=TreasuryTransaction.Kind.PAYMENT,
                amount=amount,
                transaction_date=datetime.date(2027, 2, 10),
                description=f"تسوية {code}",
                counterpart_account=get_account(self.company, code),
                created_by=self.user,
            )
        self.assertEqual(self._gl("2110"), Decimal("0.00"))
        self.assertEqual(self._gl("2210"), Decimal("0.00"))
        self._assert_tb_balanced()

        # نهاية خدمة بعد المرتبات: خصم باقي السلفة 5,000 من المستحقات.
        resp = self.client.post(
            "/api/hr/eos-settlements/",
            {
                "employee": emp.pk,
                "termination_date": "2027-02-01",
                "reason": "retirement",
                "unused_leave_days": "0",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement_id = resp.data["id"]
        eos_gross = Decimal(resp.data["eos_amount"]) + Decimal(resp.data["unused_leave_amount"])
        eos_net = Decimal(resp.data["net_amount"])
        self.assertEqual(Decimal(resp.data["loan_deduction"]), Decimal("5000.00"))
        self.assertEqual(eos_net, eos_gross - Decimal("5000.00"))
        self.assertGreater(eos_net, Decimal("0"))
        resp = self.client.post(f"/api/hr/eos-settlements/{settlement_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._gl("2200"), -eos_net)
        self.assertEqual(self._gl("1150"), Decimal("0.00"))
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_balance, Decimal("0.00"))
        self.assertEqual(loan.status, EmployeeLoan.Status.SETTLED)
        resp = self.client.post(
            f"/api/hr/eos-settlements/{settlement_id}/pay/",
            # صرف نهاية الخدمة بتاريخ اليوم، قبل تاريخ تمويل الصندوق في
            # السيناريو، فيحتاج تأكيد الرصيد السالب الصريح.
            {"treasury_account": self.cash.pk, "confirm_negative_treasury": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

        # النهاية: كل المستحقات والسلف صفر، ميزان المراجعة متوازن،
        # ورصيد الخزينة التشغيلي = حساب النقدية في الأستاذ.
        for code in ("2200", "2110", "2210", "1150"):
            self.assertEqual(self._gl(code), Decimal("0.00"), code)
        self.assertEqual(available_liability_balance(self.company), Decimal("0.00"))
        self._assert_tb_balanced()
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, self._gl("1000"))
        # مصروف المرتبات الكلي = استحقاقات الدورة + إجمالي نهاية الخدمة.
        self.assertEqual(self._gl("6200"), result.earnings_total + eos_gross)
