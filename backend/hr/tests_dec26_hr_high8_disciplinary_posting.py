"""عالٍ ٨ (تقرير المراجعة العميقة ٢٦/١٢): ترحيل دورة فيها جزاء خصم.

سطر الجزاء التلقائي (DISC-<id>) مولَّد بلا مكوّن مرتبات، فكان يسقط على مسار
الاستقطاع العام الذي يشترط حساب مستحقات — ولا حساب له — فيرفض ترحيل
الدورة كلها 400: جزاء واحد يجمّد مرتبات الشركة حتى يُلغى السطر ويُستبدل
بعنصر يدوي مربوط.

الإصلاح: فرع ترحيل خاص بسطور DISC- يخفّض مصروف المرتب نفسه (حساب سطر
BASIC) مثل SICK-DED: الشركة تحتفظ بالخصم ولا التزام على أحد، والصافي
يخرج من 2200 كما هو.
"""

import datetime
from decimal import Decimal

from hr.models import EmployeeDisciplinary, PayrollCycle, PayrollResult
from hr.tests import HrTestBase


class DisciplinaryDeductionPostingTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="DZ1", basic="10000", insured=False, insurance_wage="0")

    def _posted_cycle_with_deduction(self):
        cycle_id = self._cycle()
        cycle = PayrollCycle.objects.get(pk=cycle_id)
        record = EmployeeDisciplinary.objects.create(
            employee=self.employee,
            action=EmployeeDisciplinary.Action.DEDUCTION,
            action_date=cycle.period_start + datetime.timedelta(days=2),
            description="تأخير متكرر",
            deduction_amount=Decimal("300"),
        )
        # قبل الإصلاح: هذه الخطوة تفشل 400 «عنصر الاستقطاع ... بلا حساب مستحقات».
        self._run_cycle_to(cycle_id, "posted")
        return PayrollCycle.objects.get(pk=cycle_id), record

    def test_cycle_with_disciplinary_deduction_posts(self):
        cycle, record = self._posted_cycle_with_deduction()
        self.assertEqual(cycle.status, PayrollCycle.Status.POSTED)

        result = PayrollResult.objects.get(cycle=cycle, employee=self.employee)
        lines = {line.code_snapshot: line for line in result.lines.all()}
        self.assertIn(f"DISC-{record.pk}", lines)
        deduction = lines[f"DISC-{record.pk}"].amount
        self.assertEqual(deduction, Decimal("300.0000"))
        # الصافي = 10,000 أساسي − 300 جزاء − 812.50 ضريبة شهرية.
        self.assertEqual(result.net_pay, Decimal("8887.5000"))

        entry = cycle.journal_entry
        self.assertEqual(entry.status, "POSTED")
        total_debit = sum((line.debit for line in entry.lines.all()), Decimal("0"))
        total_credit = sum((line.credit for line in entry.lines.all()), Decimal("0"))
        self.assertEqual(total_debit, total_credit, "قيد الترحيل غير متوازن")

        # الجزاء يخفّض مصروف المرتب: صافي المدين على 6200 = الأساسي − الجزاء.
        expense_lines = [line for line in entry.lines.all() if line.account.code == "6200"]
        net_expense = sum((line.debit for line in expense_lines), Decimal("0")) - sum(
            (line.credit for line in expense_lines), Decimal("0")
        )
        self.assertEqual(net_expense, lines["BASIC"].amount - deduction)

        # ولا يترك رصيدًا معلّقًا على مستحقات المرتبات: دائن 2200 = الصافي وحده.
        payable_credit = sum(
            (line.credit for line in entry.lines.all() if line.account.code == "2200"),
            Decimal("0"),
        )
        self.assertEqual(payable_credit, result.net_pay)
