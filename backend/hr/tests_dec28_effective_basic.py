"""الأساسي الساري في الحسابات (٢٨ ديسمبر ٢٠٢٦).

قاعدة أحمد: «العطلات والمكافآت النسبية تتحسب على الأساسي الجديد» — أي
الأساسي **الساري في شهر الاستحقاق**: مكافأة لشهر قبل سريان الزيادة على
القديم، ولشهر السريان أو بعده على الجديد. ومع «غير مضمومة» الأساسي لا
يتغيّر أصلًا.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from hr.models import BonusRun, PayrollComponent, SalaryIncreaseDecision
from hr.services import approve_bonus_run, apply_salary_increase
from hr.tests import HrTestBase

FEB = (datetime.date(2027, 2, 1), datetime.date(2027, 2, 28))
APR = (datetime.date(2027, 4, 1), datetime.date(2027, 4, 30))


class EffectiveBasicTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E001", basic="10000", insurance_wage="10000")
        self.bonus_component = PayrollComponent.objects.create(
            company=self.company,
            code="BONUS-PCT",
            name_ar="مكافأة نسبة",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.PERCENT_BASIC,
            default_value=Decimal("0"),
            expense_account=get_account(self.company, "6200"),
        )

    def _raise(self, apply_mode, value="10", month=3):
        decision = SalaryIncreaseDecision.objects.create(
            company=self.company,
            title="زيادة مارس",
            increase_type=SalaryIncreaseDecision.IncreaseType.PERCENT,
            value=Decimal(value),
            scope=SalaryIncreaseDecision.Scope.LIST,
            apply_mode=apply_mode,
            component_name="علاوة",
            effective_year=2027,
            effective_month=month,
            status=SalaryIncreaseDecision.Status.APPROVED,
            created_by=self.user,
            approved_by=self.approver,
        )
        decision.employees.set([self.employee])
        apply_salary_increase(decision.pk, actor=self.approver)
        self.employee.refresh_from_db()

    def _bonus_amount(self, target):
        run = BonusRun.objects.create(
            company=self.company,
            title=f"مكافأة {target[0]}",
            component=self.bonus_component,
            scope=BonusRun.Scope.LIST,
            calculation=BonusRun.Calculation.PERCENT_BASIC,
            value=Decimal("10"),
            status=BonusRun.Status.DRAFT,
            target_period_start=target[0],
            target_period_end=target[1],
            created_by=self.user,
        )
        run.employees.set([self.employee])
        approve_bonus_run(run.pk, actor=self.approver)
        line = run.lines.get(employee=self.employee)
        return line.amount, line.basic_salary_snapshot

    def test_percent_bonus_after_merged_raise_uses_the_new_basic(self):
        self._raise(SalaryIncreaseDecision.ApplyMode.MERGE_BASIC)
        self.assertEqual(self.employee.basic_salary, Decimal("11000.0000"))
        amount, snapshot = self._bonus_amount(APR)
        self.assertEqual(Decimal(amount), Decimal("1100.0000"))
        self.assertEqual(Decimal(snapshot), Decimal("11000.0000"))

    def test_percent_bonus_before_the_raise_uses_the_old_basic(self):
        self._raise(SalaryIncreaseDecision.ApplyMode.MERGE_BASIC)
        amount, snapshot = self._bonus_amount(FEB)
        self.assertEqual(Decimal(amount), Decimal("1000.0000"))
        self.assertEqual(Decimal(snapshot), Decimal("10000.0000"))

    def test_percent_bonus_with_unmerged_raise_keeps_the_old_basic(self):
        self._raise(SalaryIncreaseDecision.ApplyMode.STANDALONE)
        self.assertEqual(self.employee.basic_salary, Decimal("10000.0000"))
        for target in (FEB, APR):
            amount, snapshot = self._bonus_amount(target)
            self.assertEqual(Decimal(amount), Decimal("1000.0000"))
            self.assertEqual(Decimal(snapshot), Decimal("10000.0000"))
