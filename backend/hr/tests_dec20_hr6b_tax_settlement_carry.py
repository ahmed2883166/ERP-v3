"""HR-6ب: التسوية الضريبية لا ترفض ترحيل الدورة — تُقيَّد بالصافي وترحّل الباقي.

قرار ٢٠ ديسمبر ٢٠٢٦: الخصم بلا سقف كان يهبط بالصافي تحت الصفر فيرفض
`post_payroll_cycle` ترحيل الدورة كلها بسبب موظف واحد. القاعدة الجديدة:
يُخصم المتاح من الصافي فقط، والباقي رصيد على الموظف (سطر TAX-SETTLE-CARRY)
يُخصم من أول دورة فيها صافي متاح، والباقي يُرحّل تاني (سلسلة).
"""

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from hr.models import PayrollResult, PayrollResultLine

from .tests import HrTestBase


class TaxSettlementCarryTests(HrTestBase):
    def _posted_june_with_carry(self, employee, carry):
        june = self._cycle(period=(date(2027, 6, 1), date(2027, 6, 30)), payment="2027-07-05")
        self._run_cycle_to(june, "approved")
        result = PayrollResult.objects.get(cycle_id=june, employee=employee)
        # التسوية تُنشأ قبل الترحيل (بعد الترحيل ممنوع تعديل النتيجة) —
        # هنا بنحاكي ديسمبر اللي خرج بسطر تسوية مرحّل.
        PayrollResultLine.objects.create(
            result=result,
            code_snapshot="TAX-SETTLE",
            name_snapshot="تسوية ضريبية (خصم/ردّ)",
            kind_snapshot="deduction",
            amount=Decimal("0"),
            display_only=True,
            calculation_snapshot={"annual_settlement": True, "carry_forward": str(carry)},
        )
        resp = self.client.post(f"/api/hr/payroll-cycles/{june}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return result

    def test_carried_settlement_is_deducted_in_the_next_cycle(self):
        employee = self._employee()
        self._posted_june_with_carry(employee, "1000.00")

        july = self._cycle(period=(date(2027, 7, 1), date(2027, 7, 31)), payment="2027-08-05")
        self._run_cycle_to(july, "calculated")

        result = PayrollResult.objects.get(cycle_id=july, employee=employee)
        line = result.lines.get(code_snapshot="TAX-SETTLE-CARRY")
        self.assertEqual(line.amount, Decimal("1000.00"))
        self.assertEqual(Decimal(line.calculation_snapshot["carry_forward"]), Decimal("0.00"))

    def test_partial_deduction_carries_the_remainder(self):
        employee = self._employee()
        self._posted_june_with_carry(employee, "1000000.00")

        july = self._cycle(period=(date(2027, 7, 1), date(2027, 7, 31)), payment="2027-08-05")
        self._run_cycle_to(july, "calculated")

        result = PayrollResult.objects.get(cycle_id=july, employee=employee)
        line = result.lines.get(code_snapshot="TAX-SETTLE-CARRY")
        self.assertEqual(result.net_pay, Decimal("0.00"))
        self.assertGreater(line.amount, Decimal("0"))
        self.assertGreater(Decimal(line.calculation_snapshot["carry_forward"]), Decimal("0"))

    def test_remainder_keeps_moving_to_the_following_cycle(self):
        employee = self._employee()
        self._posted_june_with_carry(employee, "1000000.00")

        july = self._cycle(period=(date(2027, 7, 1), date(2027, 7, 31)), payment="2027-08-05")
        self._run_cycle_to(july, "posted")
        july_result = PayrollResult.objects.get(cycle_id=july, employee=employee)
        remainder = Decimal(
            july_result.lines.get(code_snapshot="TAX-SETTLE-CARRY").calculation_snapshot["carry_forward"]
        )
        self.assertGreater(remainder, Decimal("0"))

        august = self._cycle(period=(date(2027, 8, 1), date(2027, 8, 31)), payment="2027-09-05")
        self._run_cycle_to(august, "calculated")
        august_result = PayrollResult.objects.get(cycle_id=august, employee=employee)
        line = august_result.lines.get(code_snapshot="TAX-SETTLE-CARRY")
        self.assertGreater(line.amount, Decimal("0"))
        self.assertLess(Decimal(line.calculation_snapshot["carry_forward"]), remainder)

    def test_december_settlement_is_capped_so_posting_is_not_blocked(self):
        """تسوية ديسمبر أكبر من الصافي: تُقيَّد بالصافي، والباقي رصيد مرحّل.

        التسوية الضريبية السنوية هنا مضبوطة بـpatch (٥٠٬٠٠٠) لأن المطلوب
        اختبار حدّ التقيد نفسه لا حساب الضريبة: قبل الإصلاح كان الصافي
        يهبط تحت الصفر فيرفض الترحيل.
        """
        employee = self._employee()
        june = self._cycle(period=(date(2027, 6, 1), date(2027, 6, 30)), payment="2027-07-05")
        self._run_cycle_to(june, "posted")
        december = self._cycle(period=(date(2027, 12, 1), date(2027, 12, 31)), payment="2028-01-05")
        with patch("hr.services.annual_tax_adjustment", return_value=Decimal("50000")):
            self._run_cycle_to(december, "calculated")

        result = PayrollResult.objects.get(cycle_id=december, employee=employee)
        line = result.lines.get(code_snapshot="TAX-SETTLE")
        self.assertGreaterEqual(result.net_pay, Decimal("0"))
        self.assertGreater(line.amount, Decimal("0"))
        self.assertEqual(
            Decimal(line.calculation_snapshot["carry_forward"]),
            Decimal("50000") - line.amount,
        )
