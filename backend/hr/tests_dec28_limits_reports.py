"""تستات ٢٨/١٢/٢٠٢٦: حدود المكافآت والزيادات · بدل العطلات · تقرير الأجر التأميني.

قرار أحمد: الحدود اختيارية — فاضية = بلا قيد. والنسبة تُحسب من أساسي كل
موظف على حدة. وبدل العطلات = أجر اليوم × ٢ × أيام العطلات المدفوعة التي
حضرها فعلًا. وتقرير الأجر التأميني يقسم على ١٢ دايمًا ويشمل الخاضعين
للتأمينات فقط، وفيه البدلات الثابتة.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from hr.models import (
    AttendanceRecord,
    BonusRun,
    EmployeeComponent,
    EmployeeInsuranceEvent,
    HolidayAllowanceRun,
    PayrollComponent,
    PayrollCycle,
    PayrollResult,
    PayrollResultLine,
    PublicHoliday,
    SalaryIncreaseDecision,
)
from hr.services import (
    apply_insurance_wage_changes,
    apply_salary_increase,
    approve_bonus_run,
    approve_holiday_allowance_run,
    approve_salary_increase,
    component_in_eos_base,
    holiday_days_attended,
    money,
    salary_for_date,
)
from reports.services import insurance_wage_report
from hr.tests import make_company, make_user
from hr.tests_branch_scope import make_employee


def bonus_component(company):
    return PayrollComponent.objects.create(
        company=company,
        code="BONUS28",
        name_ar="مكافأة",
        kind=PayrollComponent.Kind.EARNING,
        method=PayrollComponent.Method.MANUAL,
    )


class BonusLimitTests(TestCase):
    """حدود المكافأة: مبلغ/نسبة · فاضية = بلا قيد · أدنى > أقصى = خطأ."""

    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        self.maker = make_user(self.company, self.branch, "bonus_maker28", "hr", self.roles)
        self.approver = make_user(self.company, self.branch, "bonus_approver28", "admin", self.roles)
        self.emp = make_employee(self.company, self.branch, "B200")
        self.emp2 = make_employee(self.company, self.branch, "B201")
        # الأساسي محمي من الكتابة المباشرة (حفظ الأثر التاريخي)، فالتست
        # يعدّله على مستوى الـqueryset ليبقى الغرض كما هو: موظفان بأساسيين مختلفين.
        type(self.emp2).objects.filter(pk=self.emp2.pk).update(basic_salary=Decimal("20000"))
        self.emp2.refresh_from_db()
        self.component = bonus_component(self.company)

    def _run(self, **kwargs):
        return BonusRun.objects.create(
            company=self.company,
            title="دورة حدود",
            component=self.component,
            scope=BonusRun.Scope.LIST,
            calculation=kwargs.pop("calculation", BonusRun.Calculation.FIXED),
            value=kwargs.pop("value", Decimal("0")),
            created_by=self.maker,
            **kwargs,
        )

    def _approve(self, run):
        run.employees.set([self.emp, self.emp2])
        approve_bonus_run(run.pk, actor=self.approver)
        return {line.employee_id: line.amount for line in run.lines.all()}

    def test_max_fixed_caps_every_amount(self):
        run = self._run(value=Decimal("5000"), max_value=Decimal("1000"), max_type="fixed")
        amounts = self._approve(run)
        self.assertEqual(amounts[self.emp.pk], Decimal("1000.00"))
        self.assertEqual(amounts[self.emp2.pk], Decimal("1000.00"))

    def test_min_fixed_raises_every_amount(self):
        run = self._run(value=Decimal("100"), min_value=Decimal("500"), min_type="fixed")
        amounts = self._approve(run)
        self.assertEqual(amounts[self.emp.pk], Decimal("500.00"))

    def test_max_percent_uses_each_employee_basic(self):
        run = self._run(
            calculation=BonusRun.Calculation.PERCENT_BASIC,
            value=Decimal("50"),
            max_value=Decimal("10"),
            max_type="percent",
        )
        amounts = self._approve(run)
        self.assertEqual(amounts[self.emp.pk], Decimal("1000.00"))  # ١٠٪ من ١٠٠٠٠
        self.assertEqual(amounts[self.emp2.pk], Decimal("2000.00"))  # ١٠٪ من ٢٠٠٠٠

    def test_no_limits_leaves_amounts_unchanged(self):
        run = self._run(value=Decimal("3000"))
        amounts = self._approve(run)
        self.assertEqual(amounts[self.emp.pk], Decimal("3000.00"))
        self.assertEqual(amounts[self.emp2.pk], Decimal("3000.00"))

    def test_min_above_max_same_type_is_rejected(self):
        run = self._run(
            value=Decimal("500"),
            min_value=Decimal("900"),
            min_type="fixed",
            max_value=Decimal("800"),
            max_type="fixed",
        )
        with self.assertRaises(ValidationError):
            self._approve(run)


class SalaryIncreaseLimitTests(TestCase):
    """نفس الحالات على قرار الزيادة."""

    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        self.maker = make_user(self.company, self.branch, "inc_maker28", "hr", self.roles)
        self.approver = make_user(self.company, self.branch, "inc_approver28", "admin", self.roles)
        self.emp = make_employee(self.company, self.branch, "I300")
        self.emp2 = make_employee(self.company, self.branch, "I301")
        # الأساسي محمي من الكتابة المباشرة (حفظ الأثر التاريخي)، فالتست
        # يعدّله على مستوى الـqueryset ليبقى الغرض كما هو: موظفان بأساسيين مختلفين.
        type(self.emp2).objects.filter(pk=self.emp2.pk).update(basic_salary=Decimal("20000"))
        self.emp2.refresh_from_db()

    def _decision(self, **kwargs):
        decision = SalaryIncreaseDecision.objects.create(
            company=self.company,
            title="قرار حدود",
            increase_type=kwargs.pop("increase_type", SalaryIncreaseDecision.IncreaseType.FIXED),
            value=kwargs.pop("value", Decimal("0")),
            scope=SalaryIncreaseDecision.Scope.LIST,
            effective_year=2026,
            effective_month=3,
            created_by=self.maker,
            **kwargs,
        )
        decision.employees.set([self.emp, self.emp2])
        return decision

    def _approve(self, decision):
        # مسارنا: اعتماد ثم تطبيق — سطور القرار تُكتب في التطبيق (لا في الاعتماد).
        approve_salary_increase(decision.pk, actor=self.approver)
        apply_salary_increase(decision.pk, actor=self.approver)
        return {line.employee_id: line for line in decision.lines.all()}

    def test_max_fixed_caps_every_increase(self):
        decision = self._decision(value=Decimal("5000"), max_value=Decimal("1000"), max_type="fixed")
        lines = self._approve(decision)
        self.assertEqual(lines[self.emp.pk].new_salary, Decimal("11000.00"))

    def test_min_fixed_raises_every_increase(self):
        decision = self._decision(value=Decimal("100"), min_value=Decimal("500"), min_type="fixed")
        lines = self._approve(decision)
        self.assertEqual(lines[self.emp.pk].new_salary, Decimal("10500.00"))

    def test_max_percent_uses_each_employee_basic(self):
        decision = self._decision(
            increase_type=SalaryIncreaseDecision.IncreaseType.PERCENT,
            value=Decimal("50"),
            max_value=Decimal("10"),
            max_type="percent",
        )
        lines = self._approve(decision)
        self.assertEqual(lines[self.emp.pk].new_salary, Decimal("11000.00"))
        self.assertEqual(lines[self.emp2.pk].new_salary, Decimal("22000.00"))

    def test_no_limits_leaves_increase_unchanged(self):
        decision = self._decision(value=Decimal("2000"))
        lines = self._approve(decision)
        self.assertEqual(lines[self.emp.pk].new_salary, Decimal("12000.00"))

    def test_min_above_max_same_type_is_rejected(self):
        decision = self._decision(
            value=Decimal("500"),
            min_value=Decimal("900"),
            min_type="fixed",
            max_value=Decimal("800"),
            max_type="fixed",
        )
        with self.assertRaises(ValidationError):
            self._approve(decision)


class SalaryIncreaseStatementModeTests(TestCase):
    """الكشف في الحالتين: «تضم» يغيّر الأساسي، و«بند مستقل» لا يلمسه."""

    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        self.maker = make_user(self.company, self.branch, "mode_maker28", "hr", self.roles)
        self.approver = make_user(self.company, self.branch, "mode_approver28", "admin", self.roles)
        self.emp = make_employee(self.company, self.branch, "M400")

    def _apply(self, apply_mode, component_name=""):
        decision = SalaryIncreaseDecision.objects.create(
            company=self.company,
            title="قرار نمط",
            increase_type=SalaryIncreaseDecision.IncreaseType.FIXED,
            value=Decimal("1000"),
            scope=SalaryIncreaseDecision.Scope.LIST,
            apply_mode=apply_mode,
            component_name=component_name,
            effective_year=2026,
            effective_month=3,
            created_by=self.maker,
        )
        decision.employees.set([self.emp])
        approve_salary_increase(decision.pk, actor=self.approver)
        apply_salary_increase(decision.pk, actor=self.approver)
        return decision

    def test_merge_basic_changes_the_basic(self):
        self._apply(SalaryIncreaseDecision.ApplyMode.MERGE_BASIC)
        self.assertEqual(salary_for_date(self.emp, datetime.date(2026, 3, 1)), Decimal("11000.00"))

    def test_standalone_keeps_basic_and_adds_a_component(self):
        decision = self._apply(SalaryIncreaseDecision.ApplyMode.STANDALONE, component_name="زيادة غير مضمومة")
        self.assertEqual(salary_for_date(self.emp, datetime.date(2026, 3, 1)), Decimal("10000.00"))
        # اسم البند = عنوان القرار (قرار أحمد: سطر الكشف يبان بعنوان القرار)،
        # لا اسم الحقل component_name.
        assignment = EmployeeComponent.objects.get(employee=self.emp, component__name_ar=decision.title)
        self.assertEqual(assignment.value, Decimal("1000.00"))
        self.assertFalse(component_in_eos_base(assignment.component))
        self.assertFalse(assignment.component.affects_insurance_base)
        self.assertEqual(decision.apply_mode, SalaryIncreaseDecision.ApplyMode.STANDALONE)


class HolidayAllowanceTests(TestCase):
    """بدل العطلات = أجر اليوم × ٢ × أيام العطلات المدفوعة التي حضرها فعلًا."""

    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        self.maker = make_user(self.company, self.branch, "hol_maker28", "hr", self.roles)
        self.approver = make_user(self.company, self.branch, "hol_approver28", "admin", self.roles)
        self.emp = make_employee(self.company, self.branch, "H500")
        self.component = PayrollComponent.objects.create(
            company=self.company,
            code="HOL28",
            name_ar="بدل عطلات",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.MANUAL,
        )
        self.paid = PublicHoliday.objects.create(
            company=self.company,
            date=datetime.date(2026, 1, 7),
            name_ar="عيد الميلاد",
            is_paid=True,
        )
        self.unpaid = PublicHoliday.objects.create(
            company=self.company,
            date=datetime.date(2026, 1, 25),
            name_ar="عطلة غير مدفوعة",
            is_paid=False,
        )

    def _attendance(self, day, status):
        AttendanceRecord.objects.create(employee=self.emp, work_date=day, status=status)

    def test_only_present_on_paid_holidays_counts(self):
        self._attendance(self.paid.date, AttendanceRecord.Status.PRESENT)
        self._attendance(self.unpaid.date, AttendanceRecord.Status.PRESENT)
        self._attendance(datetime.date(2026, 1, 12), AttendanceRecord.Status.PRESENT)
        self.assertEqual(holiday_days_attended(self.emp, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31)), 1)

    def test_holiday_status_record_does_not_count(self):
        self._attendance(self.paid.date, AttendanceRecord.Status.HOLIDAY)
        self.assertEqual(holiday_days_attended(self.emp, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31)), 0)

    def test_approval_pays_double_day_for_attended_holiday(self):
        self._attendance(self.paid.date, AttendanceRecord.Status.PRESENT)
        run = HolidayAllowanceRun.objects.create(
            company=self.company,
            title="بدل عطلات يناير",
            component=self.component,
            period_start=datetime.date(2026, 1, 1),
            period_end=datetime.date(2026, 1, 31),
            created_by=self.maker,
        )
        approve_holiday_allowance_run(run.pk, actor=self.approver)
        run.refresh_from_db()
        line = run.lines.get()
        expected_daily = money(Decimal("10000") / Decimal("30"))
        self.assertEqual(line.holiday_days, 1)
        self.assertEqual(line.amount, money(expected_daily * 2))
        self.assertEqual(run.status, HolidayAllowanceRun.Status.APPROVED)

    def test_no_attendance_means_no_lines(self):
        run = HolidayAllowanceRun.objects.create(
            company=self.company,
            title="بدل عطلات بلا حضور",
            component=self.component,
            period_start=datetime.date(2026, 1, 1),
            period_end=datetime.date(2026, 1, 31),
            created_by=self.maker,
        )
        with self.assertRaises(ValidationError):
            approve_holiday_allowance_run(run.pk, actor=self.approver)


class InsuranceWageReportTests(TestCase):
    """تقرير الأجر التأميني: ÷١٢ ثابت · الخاضعون فقط · البدلات الثابتة داخلة."""

    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        self.hr = make_user(self.company, self.branch, "ins_report28", "hr", self.roles)
        self.insured = make_employee(self.company, self.branch, "W600")
        self.insured.is_insured = True
        self.insured.save(update_fields=("is_insured",))
        self.not_insured = make_employee(self.company, self.branch, "W601")
        self.not_insured.is_insured = False
        self.not_insured.save(update_fields=("is_insured",))

        self.fixed_allowance = PayrollComponent.objects.create(
            company=self.company,
            code="HOUSE28",
            name_ar="بدل سكن",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("1000"),
            is_variable=False,
        )
        self.variable = PayrollComponent.objects.create(
            company=self.company,
            code="VAR28",
            name_ar="بند متغير",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("500"),
            is_variable=True,
        )
        self.bonus = PayrollComponent.objects.create(
            company=self.company,
            code="BON28",
            name_ar="مكافأة",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.MANUAL,
            account_type=PayrollComponent.AccountType.BONUS,
        )

        self.cycle = PayrollCycle.objects.create(
            company=self.company,
            period_start=datetime.date(2026, 1, 1),
            period_end=datetime.date(2026, 1, 31),
            payment_date=datetime.date(2026, 2, 1),
            status=PayrollCycle.Status.DRAFT,
            created_by=self.hr,
        )
        for employee in (self.insured, self.not_insured):
            result = PayrollResult.objects.create(
                cycle=self.cycle,
                employee=employee,
                basic_salary_snapshot=Decimal("10000"),
                earnings_total=Decimal("12500"),
                employee_deductions_total=Decimal("0"),
                employer_share_total=Decimal("0"),
                net_pay=Decimal("12500"),
                company_cost=Decimal("12500"),
            )
            self._line(result, None, "BASIC", "الراتب الأساسي", Decimal("10000"))
            self._line(result, self.fixed_allowance, "HOUSE28", "بدل سكن", Decimal("1000"))
            self._line(result, self.variable, "VAR28", "بند متغير", Decimal("500"))
            self._line(result, self.bonus, "BON28", "مكافأة", Decimal("1000"))
        # الدورة تُرحَّل بعد بناء السطور (حارس الدورة يمنع الكتابة بعد الترحيل).
        PayrollCycle.objects.filter(pk=self.cycle.pk).update(status=PayrollCycle.Status.POSTED)

    def _line(self, result, component, code, name, amount):
        PayrollResultLine.objects.create(
            result=result,
            component=component,
            code_snapshot=code,
            name_snapshot=name,
            kind_snapshot="earning",
            amount=amount,
        )

    def _report(self, **kwargs):
        return insurance_wage_report(
            self.company, date_from=datetime.date(2026, 1, 1), date_to=datetime.date(2026, 1, 31), **kwargs
        )

    def test_non_insured_employee_is_excluded(self):
        report = self._report()
        codes = [row["employee_code"] for row in report["rows"]]
        self.assertEqual(codes, ["W600"])

    def test_divisor_is_always_twelve(self):
        report = self._report()
        row = report["rows"][0]
        self.assertEqual(row["divisor"], 12)
        # 10000 أساسي + 1000 ثابت + 1000 مكافأة + 500 متغير = 12500 ÷ 12
        self.assertEqual(row["total"], Decimal("12500.00"))
        self.assertEqual(row["insurance_wage"], money(Decimal("12500") / Decimal("12")))

    def test_fixed_allowances_are_included_in_total(self):
        row = self._report()["rows"][0]
        self.assertEqual(row["fixed"], Decimal("1000.00"))
        self.assertEqual(row["other"], Decimal("500.00"))
        self.assertEqual(row["bonus"], Decimal("1000.00"))

    def test_manual_override_wins_over_computed_value(self):
        row = self._report(overrides={self.insured.pk: "2000"})["rows"][0]
        self.assertEqual(row["insurance_wage"], Decimal("2000.00"))
        self.assertEqual(row["computed_insurance_wage"], money(Decimal("12500") / Decimal("12")))
        self.assertTrue(row["edited"])

    def test_apply_all_records_insurance_events_not_direct_writes(self):
        result = apply_insurance_wage_changes(
            self.company,
            [(self.insured.pk, Decimal("1500"))],
            event_date=datetime.date(2026, 1, 1),
            actor=self.hr,
        )
        self.assertEqual(result["applied_count"], 1)
        self.insured.refresh_from_db()
        self.assertEqual(self.insured.insurance_wage, Decimal("1500.00"))
        event = EmployeeInsuranceEvent.objects.filter(
            employee=self.insured, action=EmployeeInsuranceEvent.Action.WAGE_CHANGE
        ).latest("pk")
        self.assertEqual(event.insurance_wage_snapshot, Decimal("1500.00"))
