"""قيمة علاوة لكل موظف لوحده + قاعدة يناير + تقرير العلاوات.

قرار أحمد ٢٨/١٢/٢٠٢٦:
- مفيش «نسبة/مبلغ واحد للكل»: كل سطر ليه نوعه وقيمته، والفاضي يرجع لقيمة القرار.
- أجر التأمين ما بيتغيّرش مع العلاوة، ولو العلاوة في شهر المراجعة يظهر تعديل
  **مقترح** لا تحديث تلقائي.
- تقرير العلاوات: الاسم · الأساسي · العلاوة · الأساسي الجديد، من سطور
  القرارات المطبَّقة (لقطة قبل/بعد) لا من بطاقة الموظف.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from hr.models import Employee, SalaryIncreaseDecision
from hr.services import (
    apply_salary_increase,
    approve_salary_increase,
    assign_default_components,
    preview_salary_increase,
    salary_for_date,
    salary_increase_report,
)
from hr.tests import make_company, make_user


def make_employee(company, branch, code, basic_salary="10000", insured=True):
    employee = Employee.objects.create(
        company=company,
        code=code,
        full_name_ar=f"موظف {code}",
        branch=branch,
        hire_date=datetime.date(2026, 1, 1),
        basic_salary=Decimal(basic_salary),
        contract_type="permanent",
        currency=company.currency,
        is_insured=insured,
        insurance_wage=Decimal(basic_salary) if insured else Decimal("0"),
    )
    assign_default_components(employee)
    return employee


class SalaryIncreasePerEmployeeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()
        cls.hr = make_user(cls.company, cls.branch, "hr_raise_values", "hr", cls.roles)
        cls.first = make_employee(cls.company, cls.branch, "E-ONE", "10000")
        cls.second = make_employee(cls.company, cls.branch, "E-TWO", "8000")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.hr)

    def _decision(self, **extra):
        return SalaryIncreaseDecision.objects.create(
            company=self.company,
            created_by=self.hr,
            title=extra.pop("title", "علاوة سنوية"),
            increase_type=extra.pop("increase_type", "percent"),
            value=Decimal(extra.pop("value", "10")),
            scope=extra.pop("scope", "list"),
            contract_type=extra.pop("contract_type", ""),
            effective_year=extra.pop("effective_year", 2026),
            effective_month=extra.pop("effective_month", 3),
            employee_values=extra.pop("employee_values", {}),
            **extra,
        )

    def test_each_employee_gets_their_own_type_and_value(self):
        decision = self._decision(
            employee_values={
                str(self.first.pk): {"type": "percent", "value": "10"},
                str(self.second.pk): {"type": "fixed", "value": "500"},
            }
        )
        decision.employees.set([self.first, self.second])
        approve_salary_increase(decision.pk, actor=self.admin)
        apply_salary_increase(decision.pk, actor=self.admin)

        self.assertEqual(salary_for_date(self.first, datetime.date(2026, 3, 15)), Decimal("11000"))
        self.assertEqual(salary_for_date(self.second, datetime.date(2026, 3, 15)), Decimal("8500"))
        line = decision.lines.get(employee=self.second)
        self.assertEqual(line.previous_salary, Decimal("8000"))
        self.assertEqual(line.new_salary, Decimal("8500"))

    def test_employee_without_a_value_falls_back_to_the_decision_value(self):
        decision = self._decision(value="10", employee_values={str(self.first.pk): {"value": "20"}})
        decision.employees.set([self.first, self.second])
        approve_salary_increase(decision.pk, actor=self.admin)
        apply_salary_increase(decision.pk, actor=self.admin)

        self.assertEqual(salary_for_date(self.first, datetime.date(2026, 3, 15)), Decimal("12000"))
        self.assertEqual(salary_for_date(self.second, datetime.date(2026, 3, 15)), Decimal("8800"))

    def test_preview_uses_per_employee_values_and_reports_them(self):
        preview = preview_salary_increase(
            self.company,
            scope="list",
            employees=[self.first, self.second],
            increase_type="percent",
            value=Decimal("10"),
            effective_year=2026,
            effective_month=3,
            employee_values={str(self.second.pk): {"type": "fixed", "value": "500"}},
        )
        rows = {row["code"]: row for row in preview["rows"]}
        self.assertEqual(rows["E-ONE"]["new_salary"], "11000.00")
        self.assertEqual(rows["E-TWO"]["new_salary"], "8500.00")
        self.assertEqual(rows["E-TWO"]["increase_type"], "fixed")

    def test_january_raise_shows_the_new_salary_as_the_insurance_suggestion(self):
        self.company.insurance_wage_policy = "auto"
        self.company.insurance_review_month = 1
        self.company.save(update_fields=("insurance_wage_policy", "insurance_review_month"))
        decision = self._decision(effective_month=1, employee_values={str(self.first.pk): {"value": "10"}})
        decision.employees.set([self.first])
        approve_salary_increase(decision.pk, actor=self.admin)

        # المعاينة قبل التطبيق: الصف يظهر، والمقترح هو الراتب الجديد لا الأجر الحالي.
        preview = preview_salary_increase(
            self.company,
            scope="list",
            employees=[self.first],
            increase_type="percent",
            value=Decimal("10"),
            effective_year=2026,
            effective_month=1,
        )
        self.assertTrue(preview["insurance_review"])
        row = preview["rows"][0]
        self.assertEqual(row["insurance_wage_current"], "10000.00")
        self.assertEqual(row["insurance_wage_suggested"], "11000.00")

        # التطبيق في شهر المراجعة مع «auto» يرفع أجر التأمين (قاعدة ١٣/١٢:
        # المراجعة في شهر المراجعة وحده، والـauto يعني تطبيقها بلا سؤال).
        apply_salary_increase(decision.pk, actor=self.admin)
        self.first.refresh_from_db()
        self.assertEqual(self.first.basic_salary, Decimal("11000"))
        self.assertEqual(self.first.insurance_wage, Decimal("11000"))

    def test_no_insurance_wage_sync_outside_the_review_month_even_with_auto_policy(self):
        self.company.insurance_wage_policy = "auto"
        self.company.insurance_review_month = 1
        self.company.save(update_fields=("insurance_wage_policy", "insurance_review_month"))
        decision = self._decision(effective_month=3, employee_values={str(self.first.pk): {"value": "10"}})
        decision.employees.set([self.first])
        approve_salary_increase(decision.pk, actor=self.admin)
        apply_salary_increase(decision.pk, actor=self.admin)

        # زيادة مارس لا تمسّ أجر التأمين: مراجعته في يناير وحده.
        self.first.refresh_from_db()
        self.assertEqual(self.first.basic_salary, Decimal("11000"))
        self.assertEqual(self.first.insurance_wage, Decimal("10000"))

    def test_report_reads_applied_lines_with_the_four_columns(self):
        decision = self._decision(employee_values={str(self.first.pk): {"value": "10"}})
        decision.employees.set([self.first])
        approve_salary_increase(decision.pk, actor=self.admin)
        apply_salary_increase(decision.pk, actor=self.admin)

        report = salary_increase_report(self.company, year=2026)
        self.assertEqual(report["count"], 1)
        row = report["rows"][0]
        self.assertEqual(row["name"], self.first.full_name_ar)
        self.assertEqual(row["previous_salary"], "10000.00")
        self.assertEqual(row["increase"], "1000.00")
        self.assertEqual(row["new_salary"], "11000.00")
        self.assertEqual(report["totals"]["increase"], "1000.00")

    def test_report_filters_by_contract_type(self):
        decision = self._decision(employee_values={str(self.first.pk): {"value": "10"}})
        decision.employees.set([self.first])
        approve_salary_increase(decision.pk, actor=self.admin)
        apply_salary_increase(decision.pk, actor=self.admin)

        self.assertEqual(salary_increase_report(self.company, year=2026, contract_type="fixed")["count"], 0)
        self.assertEqual(salary_increase_report(self.company, year=2026, contract_type="permanent")["count"], 1)

    def test_report_endpoint_returns_the_four_columns(self):
        decision = self._decision(employee_values={str(self.first.pk): {"value": "10"}})
        decision.employees.set([self.first])
        approve_salary_increase(decision.pk, actor=self.admin)
        apply_salary_increase(decision.pk, actor=self.admin)

        response = self.client.get("/api/hr/salary-increase-decisions/report/?year=2026")
        self.assertEqual(response.status_code, 200, response.content[:400])
        payload = response.json()
        self.assertEqual(payload["count"], 1)
        self.assertEqual(
            set(payload["rows"][0]),
            {
                "employee",
                "code",
                "name",
                "branch",
                "contract_type",
                "decision",
                "decision_title",
                "effective_date",
                "previous_salary",
                "increase",
                "new_salary",
                # علامة الحد الذي ظبط الصف (أدنى/أقصى) — أضافها قرار الحدود ٢٨/١٢.
                "limit",
            },
        )
