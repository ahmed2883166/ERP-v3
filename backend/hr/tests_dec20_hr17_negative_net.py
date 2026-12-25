"""HR-17 (أ): الصافي السالب مديونية على الموظف، لا يوقف ترحيل الدورة.

قرار صاحب العمل: صافي سالب = مديونية على الموظف، الدورة تُرحّل عادي،
يظهر تحذير لا منع، ولا خصم تلقائي من مرتب لاحق.
"""

import datetime
from decimal import Decimal

from accounting.models import JournalLine
from accounting.services import get_account
from hr.models import (
    Employee,
    EmployeeComponent,
    LeaveRequest,
    PayrollComponent,
    PayrollResult,
    PayrollResultLine,
)
from hr.services import calculate_payroll_cycle, employee_payroll_debt
from hr.tests import HrTestBase

DEBT_ACCOUNT = "1157"


class NegativeNetPayrollTests(HrTestBase):
    def _unpaid_whole_month(self, employee):
        LeaveRequest.objects.create(
            employee=employee,
            kind=LeaveRequest.Kind.UNPAID,
            start_date=datetime.date(2027, 1, 1),
            end_date=datetime.date(2027, 1, 31),
            days=Decimal("31"),
            status=LeaveRequest.Status.APPROVED,
        )
        employee.status = Employee.Status.UNPAID_LEAVE
        employee.save(update_fields=["status"])

    def _pair(self):
        unpaid = self._employee(code="E900", basic="30000", hire="2026-01-01")
        normal = self._employee(code="E901", basic="20000", hire="2026-01-01")
        self._unpaid_whole_month(unpaid)
        return unpaid, normal

    def _approved_cycle(self):
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "approved")
        return cycle_id

    def _force_negative(self, cycle_id, employee, amount=Decimal("5000")):
        """صافي سالب كما يصل من بيانات مستوردة أو تعديل يدوي على النتيجة.

        حساب الدورة نفسه لا يهبط بالصافي تحت الصفر (انظر
        test_calculation_never_goes_below_zero)، لكن حارس الترحيل قائم لمنع
        ترحيل صف بهذه الحالة — فهنا نبني الصف كاملًا: سطر استقطاع بمبلغ
        أكبر من الاستحقاق، وصافٍ سالب يقابله.
        """
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        PayrollResultLine.objects.create(
            result=result,
            component=None,
            code_snapshot="LEGACY-DED",
            name_snapshot="استقطاع قديم",
            kind_snapshot="deduction",
            amount=amount,
            display_only=False,
            calculation_snapshot={"payable_account_id": get_account(self.company, "1160").pk},
        )
        result.net_pay = -amount
        result.employee_deductions_total = result.employee_deductions_total + amount
        result.save(update_fields=("net_pay", "employee_deductions_total"))
        return result

    def _post(self, cycle_id):
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_calculation_never_goes_below_zero(self):
        unpaid, _normal = self._pair()
        deduction = PayrollComponent.objects.create(
            company=self.company,
            code="ADMIN-DED",
            name_ar="خصم إداري",
            kind=PayrollComponent.Kind.DEDUCTION,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("5000"),
            payable_account=get_account(self.company, "1160"),
            is_active=True,
        )
        EmployeeComponent.objects.create(
            employee=unpaid, component=deduction, value=Decimal("5000"), effective_from=unpaid.hire_date
        )
        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=unpaid)
        self.assertEqual(result.net_pay, Decimal("0.00"), "الاستقطاع يُقصّ على المتاح ولا يهبط بالصافي")

    def test_posting_succeeds_with_negative_net_and_records_debt(self):
        unpaid, normal = self._pair()
        cycle_id = self._approved_cycle()
        self._force_negative(cycle_id, unpaid)
        data = self._post(cycle_id)

        warnings = [row for row in data["warnings"] if row["employee_code"] == unpaid.code]
        self.assertTrue(warnings, f"لازم تحذير للموظف {unpaid.code}: {data['warnings']}")
        self.assertEqual(Decimal(warnings[0]["amount"]), Decimal("5000"))

        debt_lines = JournalLine.objects.filter(
            entry__company=self.company,
            account__code=DEBT_ACCOUNT,
            description__contains=f"[EMP-{unpaid.pk}]",
        )
        self.assertEqual(debt_lines.count(), 1)
        self.assertEqual(debt_lines.first().debit, Decimal("5000.0000"))

        normal_result = PayrollResult.objects.get(cycle_id=cycle_id, employee=normal)
        payable_credit = sum(
            line.credit
            for line in JournalLine.objects.filter(entry__company=self.company, account__code="2200", credit__gt=0)
        )
        self.assertEqual(Decimal(payable_credit), normal_result.net_pay)

    def test_debt_appears_in_employee_file(self):
        unpaid, _normal = self._pair()
        cycle_id = self._approved_cycle()
        self._force_negative(cycle_id, unpaid)
        self._post(cycle_id)
        resp = self.client.get(f"/api/hr/employees/{unpaid.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["payroll_debt"]), Decimal("5000.00"))
        self.assertEqual(employee_payroll_debt(unpaid), Decimal("5000.00"))

    def test_aging_report_lists_the_debt(self):
        unpaid, _normal = self._pair()
        cycle_id = self._approved_cycle()
        self._force_negative(cycle_id, unpaid)
        self._post(cycle_id)
        resp = self.client.get("/api/hr/employees/payroll-debt-aging/")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = [row for row in resp.data["rows"] if row["employee_id"] == unpaid.pk]
        self.assertTrue(rows, resp.data)
        self.assertEqual(Decimal(rows[0]["outstanding"]), Decimal("5000.00"))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("5000.00"))
        # ساعة الاختبارات مثبّتة على 2027-12-31، والقيد بتاريخ 2027-01-31.
        self.assertEqual(rows[0]["oldest_debt_date"], "2027-01-31")
        self.assertEqual(rows[0]["bucket"], "90+")
        # وبتاريخ قريب من القيد يقع في الشريحة الأولى.
        near = self.client.get("/api/hr/employees/payroll-debt-aging/", {"as_of": "2027-02-15"})
        self.assertEqual(near.status_code, 200, near.content)
        near_rows = [row for row in near.data["rows"] if row["employee_id"] == unpaid.pk]
        self.assertEqual(near_rows[0]["bucket"], "0-30")
        self.assertEqual(near_rows[0]["age_days"], 15)

    def test_payment_pays_positive_nets_only(self):
        unpaid, normal = self._pair()
        cycle_id = self._approved_cycle()
        self._force_negative(cycle_id, unpaid)
        self._post(cycle_id)
        self._fund("100000")
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/",
            {"treasury_account": self.cash.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        normal_result = PayrollResult.objects.get(cycle_id=cycle_id, employee=normal)
        paid = sum(Decimal(str(row["amount"])) for row in resp.data["payments"])
        self.assertEqual(paid, normal_result.net_pay, "المدفوع = الصافي الموجب وحده")

    def test_payment_closes_the_payable_liability_completely(self):
        unpaid, _normal = self._pair()
        cycle_id = self._approved_cycle()
        self._force_negative(cycle_id, unpaid)
        self._post(cycle_id)
        self._fund("100000")
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/",
            {"treasury_account": self.cash.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        # 2200 بعد الصرف: دائن (الالتزام المرحّل) ناقص مدين (الصرف) = صفر.
        balance = Decimal("0")
        for line in JournalLine.objects.filter(
            entry__company=self.company,
            entry__status="posted",
            account__code="2200",
        ):
            balance += line.credit - line.debit
        self.assertEqual(balance, Decimal("0.0000"), "التزام 2200 لازم يتقفل بالكامل بعد الصرف")

    def test_debt_is_not_deducted_automatically_from_the_next_cycle(self):
        unpaid, _normal = self._pair()
        cycle_id = self._approved_cycle()
        self._force_negative(cycle_id, unpaid)
        self._post(cycle_id)
        before = employee_payroll_debt(unpaid)
        next_cycle = self._cycle(period=(datetime.date(2027, 2, 1), datetime.date(2027, 2, 28)), payment="2027-03-05")
        calculate_payroll_cycle(next_cycle, actor=self.user)
        self.assertEqual(employee_payroll_debt(unpaid), before, "لا خصم تلقائي للمديونية من دورة لاحقة")
