"""طريقة «عدد أيام × أجر اليوم» في دورة المكافآت (٢٨ ديسمبر ٢٠٢٦).

الأساسي الساري في شهر الاستحقاق ÷ مقسم مجموعة القواعد (٣٠ افتراضيًا) × الأيام،
واللقطة على السطر تحمل الأيام وأجر اليوم حتى يطبع الكشف ما حُسب بالضبط.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from hr.models import BonusRun, PayrollComponent
from hr.services import approve_bonus_run, money
from hr.tests import HrTestBase

PERIOD = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))


class BonusDaysTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E001", basic="10000", insurance_wage="10000")
        self.component = PayrollComponent.objects.create(
            company=self.company,
            code="BONUS-DAYS",
            name_ar="مكافأة أيام",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("0"),
            expense_account=get_account(self.company, "6200"),
        )

    def _run(self, days):
        run = BonusRun.objects.create(
            company=self.company,
            title=f"مكافأة {days} أيام",
            component=self.component,
            scope=BonusRun.Scope.LIST,
            calculation=BonusRun.Calculation.DAYS,
            value=Decimal("0"),
            days=days,
            status=BonusRun.Status.DRAFT,
            target_period_start=PERIOD[0],
            target_period_end=PERIOD[1],
            created_by=self.user,
        )
        run.employees.set([self.employee])
        approve_bonus_run(run.pk, actor=self.approver)
        return run.lines.get(employee=self.employee)

    def test_amount_is_days_times_daily_rate_from_the_basic(self):
        line = self._run(5)
        daily = money(Decimal("10000") / Decimal("30"))
        self.assertEqual(line.days, 5)
        self.assertEqual(line.daily_rate, daily)
        self.assertEqual(line.amount, money(daily * Decimal("5")))
        self.assertEqual(line.basic_salary_snapshot, Decimal("10000.0000"))

    def test_zero_days_is_refused(self):
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            self._run(0)
