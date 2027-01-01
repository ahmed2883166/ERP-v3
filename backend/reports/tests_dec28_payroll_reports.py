"""تقارير المرتبات الثلاثة (٢٨ ديسمبر ٢٠٢٦): المكافآت · العلاوات · الدورة المجمّعة.

القاعدة الحاكمة: رقم واحد في التقرير لازم يطابق اللي مخزّن في الدورة/المستند
(سطور المكافأة، سطور قرار الزيادة، حقول نتيجة الدورة) — لا إعادة حساب في
التقرير. والتصدير من نفس مسار العرض وبصلاحية الرواتب `reports:view_payroll`.
"""

import datetime
from decimal import Decimal

from rest_framework.test import APIClient

from accounting.services import get_account
from core.clock import local_date
from core.models import User
from hr.models import (
    BonusLine,
    BonusRun,
    PayrollComponent,
    PayrollResult,
    SalaryIncreaseDecision,
    SalaryIncreaseLine,
)
from hr.tests import HrTestBase
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role
from reports.services import bonus_report, payroll_cycle_report, salary_increase_report

JAN = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
FEB = (datetime.date(2027, 2, 1), datetime.date(2027, 2, 28))
# شهر تقرير المكافآت وحده مُزاح للخلف: تاريخ إنشاء الدورة الحقيقي (يوم
# التشغيل) يقع على أول يناير فيختلط بسطور الشهر المستهدف في تقرير يوم
# الإنشاء. تقرير الزيادات يبقى على يناير لأن قراره ساري في يناير ٢٠٢٧.
BONUS_PERIOD = (datetime.date(2026, 12, 1), datetime.date(2026, 12, 31))


class PayrollReportsBase(HrTestBase):
    """أدوات مشتركة: عميل لكل مستخدم، ودور بتقرير عام بلا صلاحية مرتبات."""

    def _get(self, user, path, **params):
        query = {"company": self.company.pk}
        query.update(params)
        client = APIClient()
        client.force_authenticate(user=user)
        return client.get(path, query)

    def _user_with(self, name, action):
        role = Role.objects.create(company=self.company, code=f"{name}_role", name_ar=f"دور {name}")
        permission = Permission.objects.get(module__code="reports", action=action)
        RolePermission.objects.create(role=role, permission=permission)
        user = User.objects.create_user(
            username=name,
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(user, role, self.company, self.branch)
        return user


class BonusReportTests(PayrollReportsBase):
    def setUp(self):
        super().setUp()
        self.first = self._employee(code="E001", basic="10000")
        self.second = self._employee(code="E002", basic="8000")
        # «BONUS-PERF» بند مبذور مع الشركة (hr/services.py)؛ إنشاؤه مرة
        # ثانية يخبط القيد الفريد (company, code) — نعيد استخدامه.
        self.component, _ = PayrollComponent.objects.get_or_create(
            company=self.company,
            code="BONUS-PERF",
            defaults={
                "name_ar": "مكافأة أداء",
                "kind": PayrollComponent.Kind.EARNING,
                "method": PayrollComponent.Method.FIXED,
                "default_value": Decimal("0"),
                "expense_account": get_account(self.company, "6200"),
            },
        )
        self.run = self._bonus_run()
        BonusLine.objects.create(run=self.run, employee=self.first, amount=Decimal("1500"))
        BonusLine.objects.create(run=self.run, employee=self.second, amount=Decimal("500"))

    def _bonus_run(self, target=BONUS_PERIOD, calculation=BonusRun.Calculation.FIXED, status=BonusRun.Status.APPROVED):
        return BonusRun.objects.create(
            company=self.company,
            title="مكافأة يناير",
            component=self.component,
            scope=BonusRun.Scope.ALL,
            calculation=calculation,
            value=Decimal("1000"),
            status=status,
            target_period_start=target[0] if target else None,
            target_period_end=target[1] if target else None,
        )

    def _report(self, date_from=BONUS_PERIOD[0], date_to=BONUS_PERIOD[1], **kwargs):
        return bonus_report(self.company, date_from, date_to, **kwargs)

    def test_rows_and_total_match_bonus_lines(self):
        report = self._report()
        self.assertEqual(len(report["rows"]), 2)
        self.assertEqual(Decimal(report["totals"]["amount"]), Decimal("2000"))
        self.assertEqual(report["totals"]["employee_count"], 2)
        self.assertEqual(report["totals"]["run_count"], 1)
        # المجموع = مجموع سطور المكافأة المخزّنة نفسها.
        stored = sum((line.amount for line in BonusLine.objects.filter(run__company=self.company)), Decimal("0"))
        self.assertEqual(Decimal(report["totals"]["amount"]), stored)

    def test_columns_carry_the_screen_fields(self):
        row = next(item for item in self._report()["rows"] if item["employee_code"] == "E001")
        self.assertEqual(row["employee_name"], "موظف اختبار")
        self.assertEqual(row["calculation_label"], "مبلغ ثابت لكل موظف")
        self.assertEqual(row["run_title"], "مكافأة يناير")
        self.assertEqual(row["run_status_label"], "معتمدة — بانتظار دورة مرتبات")
        self.assertEqual(Decimal(row["amount"]), Decimal("1500"))
        # مكافأة ثابتة: الأساس يبقى فاضيًا (لا نسبة على أساسي).
        self.assertEqual(row["basic"], "")

    def test_period_reads_target_payout_period(self):
        """الدورة المستهدفة فبراير لا تظهر في تقرير يناير."""
        feb_run = self._bonus_run(target=FEB)
        BonusLine.objects.create(run=feb_run, employee=self.first, amount=Decimal("700"))
        self.assertEqual(len(self._report()["rows"]), 2)
        february = self._report(FEB[0], FEB[1])
        self.assertEqual([row["amount"] for row in february["rows"]], ["700.00"])
        self.assertEqual(february["totals"]["run_count"], 1)

    def test_calculation_filter(self):
        percent_run = self._bonus_run(calculation=BonusRun.Calculation.PERCENT_BASIC)
        BonusLine.objects.create(
            run=percent_run, employee=self.first, amount=Decimal("1000"), basic_salary_snapshot=Decimal("10000")
        )
        fixed_only = self._report(calculation=BonusRun.Calculation.FIXED)
        self.assertEqual(fixed_only["totals"]["lines"], 2)
        percent_only = self._report(calculation=BonusRun.Calculation.PERCENT_BASIC)
        self.assertEqual(percent_only["totals"]["lines"], 1)
        self.assertEqual(Decimal(percent_only["rows"][0]["basic"]), Decimal("10000"))

    def test_status_filter(self):
        draft_run = self._bonus_run(status=BonusRun.Status.DRAFT)
        BonusLine.objects.create(run=draft_run, employee=self.second, amount=Decimal("300"))
        approved_only = self._report(status=BonusRun.Status.APPROVED)
        self.assertEqual(approved_only["totals"]["lines"], 2)
        self.assertEqual(self._report()["totals"]["lines"], 3)
        draft_only = self._report(status=BonusRun.Status.DRAFT)
        self.assertEqual(draft_only["totals"]["lines"], 1)

    def test_employee_and_branch_filters(self):
        self.assertEqual(len(self._report(employee=self.second.pk)["rows"]), 1)
        self.assertEqual(len(self._report(branch=self.branch)["rows"]), 2)
        other_branch = self.company.branches.create(name="فرع آخر")
        self.assertEqual(len(self._report(branch=other_branch)["rows"]), 0)

    def test_run_without_target_period_falls_back_to_creation_date(self):
        run = self._bonus_run(target=None)
        BonusLine.objects.create(run=run, employee=self.first, amount=Decimal("900"))
        # التاريخ المحلي لا UTC: بين منتصف الليل وUTC يكون «يوم الأمس»،
        # فيقع السطر خارج نافذة اليوم الذي بُنيت عليه الدورة.
        created = local_date(run.created_at)
        report = self._report(created, created)
        self.assertEqual([row["amount"] for row in report["rows"]], ["900.00"])
        self.assertEqual(self._report()["totals"]["lines"], 2)


class SalaryIncreaseReportTests(PayrollReportsBase):
    def setUp(self):
        super().setUp()
        self.first = self._employee(code="E001", basic="10000")
        self.second = self._employee(code="E002", basic="8000")
        self.decision = SalaryIncreaseDecision.objects.create(
            company=self.company,
            title="زيادة يناير ٢٠٢٧",
            increase_type=SalaryIncreaseDecision.IncreaseType.PERCENT,
            value=Decimal("10"),
            scope=SalaryIncreaseDecision.Scope.ALL,
            apply_mode=SalaryIncreaseDecision.ApplyMode.MERGE_BASIC,
            effective_year=2027,
            effective_month=1,
            status=SalaryIncreaseDecision.Status.APPLIED,
        )
        SalaryIncreaseLine.objects.create(
            decision=self.decision,
            employee=self.first,
            contract_type="permanent",
            previous_salary=Decimal("10000"),
            new_salary=Decimal("11000"),
        )
        SalaryIncreaseLine.objects.create(
            decision=self.decision,
            employee=self.second,
            contract_type="fixed",
            previous_salary=Decimal("8000"),
            new_salary=Decimal("8800"),
        )

    def _report(self, date_from=JAN[0], date_to=JAN[1], **kwargs):
        return salary_increase_report(self.company, date_from, date_to, **kwargs)

    def test_increase_is_new_minus_previous_and_totals_sum_lines(self):
        report = self._report()
        self.assertEqual(len(report["rows"]), 2)
        self.assertEqual(Decimal(report["totals"]["previous"]), Decimal("18000"))
        self.assertEqual(Decimal(report["totals"]["increase"]), Decimal("1800"))
        self.assertEqual(Decimal(report["totals"]["new"]), Decimal("19800"))
        row = next(item for item in report["rows"] if item["employee_code"] == "E001")
        self.assertEqual(Decimal(row["increase"]), Decimal("1000"))
        self.assertEqual(
            Decimal(row["previous_salary"]) + Decimal(row["increase"]),
            Decimal(row["new_salary"]),
        )

    def test_effective_date_is_first_day_of_effective_month(self):
        report = self._report()
        self.assertEqual(report["rows"][0]["effective_date"], "2027-01-01")

    def test_period_outside_effective_month_is_empty(self):
        self.assertEqual(self._report(FEB[0], FEB[1])["rows"], [])

    def test_contract_type_filter_uses_the_line_snapshot(self):
        self.assertEqual(len(self._report(contract_type="permanent")["rows"]), 1)
        self.assertEqual(len(self._report(contract_type="fixed")["rows"]), 1)
        self.assertEqual(len(self._report(contract_type="temporary")["rows"]), 0)

    def test_draft_decision_lines_are_not_reported(self):
        draft = SalaryIncreaseDecision.objects.create(
            company=self.company,
            title="مسودة",
            increase_type=SalaryIncreaseDecision.IncreaseType.FIXED,
            value=Decimal("500"),
            scope=SalaryIncreaseDecision.Scope.ALL,
            apply_mode=SalaryIncreaseDecision.ApplyMode.MERGE_BASIC,
            effective_year=2027,
            effective_month=1,
            status=SalaryIncreaseDecision.Status.DRAFT,
        )
        SalaryIncreaseLine.objects.create(
            decision=draft,
            employee=self.first,
            contract_type="permanent",
            previous_salary=Decimal("10000"),
            new_salary=Decimal("10500"),
        )
        self.assertEqual(len(self._report()["rows"]), 2)


class PayrollCycleReportTests(PayrollReportsBase):
    def setUp(self):
        super().setUp()
        self.first = self._employee(code="E001", basic="30000")
        self.second = self._employee(code="E002", basic="12000")
        self.cycle = self._run_cycle_to(self._cycle(), "posted")

    def _report(self, **kwargs):
        return payroll_cycle_report(self.company, cycle_id=self.cycle.pk, **kwargs)

    def test_totals_match_the_stored_cycle_results_to_the_piaster(self):
        report = self._report()
        results = list(PayrollResult.objects.filter(cycle=self.cycle))
        self.assertEqual(report["totals"]["employee_count"], 2)
        self.assertEqual(Decimal(report["totals"]["earnings"]), sum(r.earnings_total for r in results))
        self.assertEqual(Decimal(report["totals"]["deductions"]), sum(r.employee_deductions_total for r in results))
        self.assertEqual(Decimal(report["totals"]["net_pay"]), sum(r.net_pay for r in results))
        self.assertEqual(Decimal(report["totals"]["employer_share"]), sum(r.employer_share_total for r in results))

    def test_net_equals_earnings_minus_deductions(self):
        report = self._report()
        totals = report["totals"]
        self.assertEqual(
            Decimal(totals["earnings"]) - Decimal(totals["deductions"]),
            Decimal(totals["net_pay"]),
        )

    def test_insurance_and_tax_are_parts_of_the_deductions(self):
        totals = self._report()["totals"]
        self.assertGreater(Decimal(totals["insurance_employee"]), Decimal("0"))
        self.assertLessEqual(
            Decimal(totals["insurance_employee"]) + Decimal(totals["tax"]),
            Decimal(totals["deductions"]),
        )

    def test_item_breakdown_earnings_sum_to_the_cycle_earnings(self):
        report = self._report()
        earnings_items = sum(
            (Decimal(item["amount"]) for item in report["items"] if item["kind"] == "earning"), Decimal("0")
        )
        self.assertEqual(earnings_items, Decimal(report["totals"]["earnings"]))

    def test_header_carries_the_cycle(self):
        header = self._report()["cycle"]
        self.assertEqual(header["id"], self.cycle.pk)
        self.assertEqual(header["period_start"], str(self.cycle.period_start))
        self.assertEqual(header["status"], self.cycle.status)
        self.assertTrue(header["status_label"])

    def test_unknown_cycle_returns_an_empty_report_with_a_note(self):
        report = payroll_cycle_report(self.company, cycle_id=999999)
        self.assertIsNone(report["cycle"])
        self.assertEqual(report["rows"], [])
        self.assertTrue(report["notes"])


class PayrollReportsApiTests(PayrollReportsBase):
    def setUp(self):
        super().setUp()
        self.first = self._employee(code="E001", basic="30000")
        self.cycle = self._run_cycle_to(self._cycle(), "posted")

    def test_cycle_report_export_matches_the_screen(self):
        screen = self._get(
            self.user,
            "/api/reports/payroll-cycle-report/",
            cycle=self.cycle.pk,
            date_from="2027-01-01",
            date_to="2027-01-31",
        )
        self.assertEqual(screen.status_code, 200, screen.content)
        net = screen.json()["totals"]["net_pay"]
        exported = self._get(
            self.user,
            "/api/reports/payroll-cycle-report/",
            cycle=self.cycle.pk,
            date_from="2027-01-01",
            date_to="2027-01-31",
            export="csv",
        )
        self.assertEqual(exported.status_code, 200, exported.content)
        self.assertEqual(exported["X-Report-Export"], "payroll-cycle-report")
        text = exported.content.decode("utf-8-sig")
        self.assertIn("صافي المستحق", text)
        # الرقم في الملف هو نفسه رقم الشاشة.
        line = next(row for row in text.splitlines() if row.startswith("صافي المستحق"))
        self.assertEqual(Decimal(line.split(",")[1].strip()), Decimal(net))

    def test_reports_require_the_payroll_permission(self):
        generic = self._user_with("generic_reports", "view")
        for path in ("bonus-report", "salary-increase-report", "payroll-cycle-report"):
            response = self._get(
                generic,
                f"/api/reports/{path}/",
                date_from="2027-01-01",
                date_to="2027-01-31",
            )
            self.assertEqual(response.status_code, 403, f"{path}: {response.content}")

    def test_reports_open_for_the_payroll_permission(self):
        payroll_user = self._user_with("payroll_reports", "view_payroll")
        for path in ("bonus-report", "salary-increase-report", "payroll-cycle-report"):
            response = self._get(
                payroll_user,
                f"/api/reports/{path}/",
                date_from="2027-01-01",
                date_to="2027-01-31",
            )
            self.assertEqual(response.status_code, 200, f"{path}: {response.content}")

    def test_every_report_exports_xlsx(self):
        for path in ("bonus-report", "salary-increase-report", "payroll-cycle-report"):
            response = self._get(
                self.user,
                f"/api/reports/{path}/",
                date_from="2027-01-01",
                date_to="2027-01-31",
                export="xlsx",
            )
            self.assertEqual(response.status_code, 200, f"{path}: {response.content}")
            self.assertEqual(response["X-Report-Export"], path)
