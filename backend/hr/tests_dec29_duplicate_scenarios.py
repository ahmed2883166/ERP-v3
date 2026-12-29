"""تكرار على نفس الموظف/الفترة: الأرقام تُجمع مرة واحدة لكل سطر، ولا تختفي.

قاعدة أحمد (٢٩/١٢): كل تقرير مالي يُراجَع بسيناريو تكرار قبل التسليم —
بندان من نفس النوع على نفس الموظف في نفس الدورة، ودورتان لنفس الفترة.
العيب اللي دفع للقاعدة: الكشف كان يبني خلاياه من قاموس بالكود، فمكافأة
١٠٠٠ + ٥٠٠ كانت تطلع ٥٠٠، والمكافأة التانية تغطي على الأولى.
"""

import datetime
from decimal import Decimal

from hr.models import PayrollCycle, PayrollResult, PayrollResultLine
from hr.payslips import payslip_register_payload
from hr.tests import HrTestBase

CENT = Decimal("0.01")


def _money(value) -> Decimal:
    return Decimal(str(value).replace(",", "")).quantize(CENT)


class PayrollRegisterDuplicateTests(HrTestBase):
    def test_two_earnings_with_the_same_code_both_show_and_sum(self):
        employee = self._employee(code="E950")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        # بندا مكافأة حقيقيان بنفس الكود على نفس النتيجة (١٠٠٠ + ٥٠٠) —
        # مش سطر عرض: سطور العرض مستثناة من القسيمة بحكم display_only.
        first = PayrollResultLine.objects.create(
            result=result,
            code_snapshot="BONUS",
            name_snapshot="مكافأة",
            kind_snapshot="earning",
            amount=Decimal("1000"),
            display_only=False,
        )
        second = PayrollResultLine.objects.create(
            result=result,
            code_snapshot="BONUS",
            name_snapshot="مكافأة",
            kind_snapshot="earning",
            amount=Decimal("500"),
            display_only=False,
        )
        resp = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/")
        self.assertEqual(resp.status_code, 200, resp.content)
        slip = resp.json()["payslips"][0]
        same_code = [line for line in slip["earnings"] if line["code"] == "BONUS"]
        self.assertEqual(len(same_code), 2, "البندان بنفس الكود لازم يظهروا كسطرين، مش سطر واحد")
        amounts = sorted(_money(line["amount"]) for line in same_code)
        self.assertEqual(amounts, sorted([_money(first.amount), _money(second.amount)]))
        # والمجموع يحمل الاثنين، لا الأخير وحده.
        earnings_sum = sum((_money(line["amount"]) for line in slip["earnings"]), Decimal("0"))
        self.assertEqual(earnings_sum, _money(slip["totals"]["earnings"]))

    def test_register_columns_keep_both_same_code_earnings(self):
        employee = self._employee(code="E951")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        PayrollResultLine.objects.create(
            result=result,
            code_snapshot="BONUS",
            name_snapshot="مكافأة",
            kind_snapshot="earning",
            amount=Decimal("1000"),
            display_only=False,
        )
        PayrollResultLine.objects.create(
            result=result,
            code_snapshot="BONUS",
            name_snapshot="مكافأة",
            kind_snapshot="earning",
            amount=Decimal("500"),
            display_only=False,
        )
        payload = payslip_register_payload(PayrollCycle.objects.get(pk=cycle_id))
        headers = payload["earnings_columns"]
        matching = [column for column in headers if column.get("code") == "BONUS"]
        self.assertEqual(len(matching), 2, "الكشف لازم يفتح عمودين للبندين المتكررين بدل ما يدمجهم")
        row = payload["rows"][0]
        values = [_money(cell) for cell in row["earnings_cells"] if cell not in ("", None)]
        self.assertIn(_money("500"), values)
        self.assertIn(_money("1000"), values)

    def test_second_cycle_for_the_same_period_is_refused(self):
        """دورتان لنفس الفترة = الشهر مدفوع مرتين: يُرفض عند الإنشاء."""
        self._employee(code="E952")
        self._cycle()
        body = {
            "period_start": "2027-01-01",
            "period_end": "2027-01-31",
            "payment_date": "2027-02-05",
            "rule_set": self.ruleset.pk,
        }
        resp = self.client.post("/api/hr/payroll-cycles/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("تتداخل", str(resp.content, "utf-8"))
        self.assertEqual(PayrollCycle.objects.filter(period_start=datetime.date(2027, 1, 1)).count(), 1)


class InsuranceWageReportDuplicateTests(HrTestBase):
    def test_two_posted_cycles_in_the_period_are_counted_and_divided_by_twelve(self):
        employee = self._employee(code="E954", basic="12000", insurance_wage="12000")
        # شهران مختلفان: دورتان لنفس الشهر مرفوضتان عند الإنشاء (اختبار مستقل).
        for period, payment in (
            (("2027-01-01", "2027-01-31"), "2027-02-05"),
            (("2027-02-01", "2027-02-28"), "2027-03-05"),
        ):
            cycle_id = self._cycle(period=period, payment=payment)
            self._run_cycle_to(cycle_id, "posted")
        resp = self.client.get(
            "/api/reports/insurance-wage-report/",
            {
                "company": self.company.pk,
                "date_from": "2027-01-01",
                "date_to": "2027-02-28",
            },
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = [row for row in resp.json()["rows"] if row["employee"] == employee.pk]
        self.assertEqual(len(rows), 1, "الموظف يظهر مرة واحدة حتى لو له دورتين مرحّلتين")
        row = rows[0]
        # دورتان مرحّلتان في الفترة (شهران): الأساسي يُجمع مرتين، والقسمة على ١٢ ثابتة.
        self.assertEqual(row["divisor"], 12)
        self.assertEqual(_money(row["basic"]), Decimal("24000.00"))
        self.assertEqual(_money(row["total"]), Decimal("24000.00"))
        self.assertEqual(_money(row["insurance_wage"]), (Decimal("24000") / Decimal("12")).quantize(CENT))


class EmployeeBranchMoveDuplicateTests(HrTestBase):
    def test_moved_employee_stays_in_the_branch_that_was_calculated(self):
        """موظف انتقل لفرع تانٍ بعد الاحتساب: قسيمته تفضل في فرع النتيجة."""
        from core.models import Branch

        employee = self._employee(code="E955")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        other = Branch.objects.create(company=self.company, name="فرع تانٍ")
        employee.branch = other
        employee.save(update_fields=("branch", "updated_at"))

        original = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/", {"branch": self.branch.pk})
        self.assertEqual(original.status_code, 200, original.content)
        codes = [slip["employee"]["code"] for slip in original.json()["payslips"]]
        self.assertIn(employee.code, codes)

        moved = self.client.get(f"/api/hr/payroll-cycles/{cycle_id}/payslips/", {"branch": other.pk})
        self.assertEqual(moved.status_code, 200, moved.content)
        moved_codes = [slip["employee"]["code"] for slip in moved.json()["payslips"]]
        self.assertNotIn(employee.code, moved_codes)
