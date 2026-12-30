"""ه١٠ — زيادة بأثر رجعي: تُطبَّق على المفتوح، والمقفول يُقيَّد بتسوية اليوم.

قرار أحمد ٢٩/١٢/٢٠٢٦: الزيادة تسري من تاريخها وتُحتسب في الدورات التي لم
تُرحَّل. الفترات المقفولة (مرحّلة أو مصروفة) لا تُعاد ولا تُلمس — أثرها
يُقيَّد في قيد تسوية صريح بتاريخ اليوم على حسابي الزيادة (مصروف/مستحق).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountingSettings, JournalEntry
from accounting.services import get_account
from hr.models import Employee, PayrollCycle, PayrollResult, SalaryIncreaseDecision
from hr.services import apply_salary_increase
from hr.tests import make_company


class RetroSalaryIncreaseTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, _roles = make_company()
        settings_row = AccountingSettings.objects.get(company=self.company)
        settings_row.salary_increase_expense_account = get_account(self.company, "6200")
        settings_row.salary_increase_payable_account = get_account(self.company, "2200")
        settings_row.save(update_fields=("salary_increase_expense_account", "salary_increase_payable_account"))

        self.today = datetime.date.today()
        self.employee = Employee.objects.create(
            company=self.company,
            code="EMP-RETRO-1",
            full_name_ar="موظف أثر رجعي",
            branch=self.branch,
            hire_date=datetime.date(self.today.year - 2, 1, 1),
            basic_salary=Decimal("10000"),
            currency=self.company.currency,
        )

        # دورة الشهر الماضي: احتُسبت بالراتب القديم ثم رُحّلت (فترة مقفولة).
        prev_start = (self.today.replace(day=1) - datetime.timedelta(days=1)).replace(day=1)
        prev_end = self.today.replace(day=1) - datetime.timedelta(days=1)
        self.closed_cycle = PayrollCycle.objects.create(
            company=self.company,
            period_start=prev_start,
            period_end=prev_end,
            payment_date=prev_end,
            status=PayrollCycle.Status.DRAFT,
        )
        self.result = PayrollResult.objects.create(
            cycle=self.closed_cycle,
            employee=self.employee,
            branch=self.branch,
            basic_salary_snapshot=Decimal("10000"),
            earnings_total=Decimal("10000"),
            employee_deductions_total=Decimal("0"),
            employer_share_total=Decimal("0"),
            net_pay=Decimal("10000"),
            company_cost=Decimal("10000"),
        )
        PayrollCycle.objects.filter(pk=self.closed_cycle.pk).update(status=PayrollCycle.Status.POSTED)

        self.decision = SalaryIncreaseDecision.objects.create(
            company=self.company,
            title="زيادة أثر رجعي",
            increase_type=SalaryIncreaseDecision.IncreaseType.PERCENT,
            value=Decimal("10"),
            scope=SalaryIncreaseDecision.Scope.LIST,
            effective_year=prev_start.year,
            effective_month=prev_start.month,
            status=SalaryIncreaseDecision.Status.APPROVED,
            created_by=self.user,
        )
        self.decision.employees.set([self.employee])

    def test_retro_difference_is_posted_as_today_settlement(self):
        apply_salary_increase(self.decision.pk, actor=self.user)
        entries = JournalEntry.objects.filter(
            company=self.company, source_type="salary_increase", source_id=str(self.decision.pk)
        )
        self.assertEqual(entries.count(), 1, "قيد تسوية واحد للأثر الرجعي")
        entry = entries.get()
        self.assertEqual(entry.entry_date, self.today, "القيد بتاريخ اليوم لا بتاريخ الفترة المقفولة")
        debit = sum(line.debit for line in entry.lines.all())
        credit = sum(line.credit for line in entry.lines.all())
        self.assertEqual(debit, credit)
        # ١٠٪ من ١٠٠٠٠ = ١٠٠٠ عن الدورة المقفولة الواحدة.
        self.assertEqual(debit, Decimal("1000.0000"))

    def test_closed_cycle_is_not_recalculated(self):
        before = PayrollResult.objects.get(pk=self.result.pk).net_pay
        apply_salary_increase(self.decision.pk, actor=self.user)
        after = PayrollResult.objects.get(pk=self.result.pk).net_pay
        self.assertEqual(before, after, "الفترة المقفولة لا تُعاد حسابها")

    def test_open_cycle_absorbs_increase_without_retro_entry(self):
        # دورة مفتوحة للشهر الحالي: الزيادة تظهر فيها عند الاحتساب، فلا قيد تسوية.
        PayrollCycle.objects.filter(pk=self.closed_cycle.pk).update(status=PayrollCycle.Status.APPROVED)
        apply_salary_increase(self.decision.pk, actor=self.user)
        self.assertFalse(
            JournalEntry.objects.filter(
                company=self.company, source_type="salary_increase", source_id=str(self.decision.pk)
            ).exists(),
            "الدورة المفتوحة تلتقط الزيادة بالاحتساب — مفيش أثر رجعي",
        )
