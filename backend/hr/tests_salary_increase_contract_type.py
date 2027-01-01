"""قرار الزيادة مربوط بنوع العقد: النطاق والحساب على النوع المختار.

أنواع العقود تخص بلد الشركة (hr/tax_packs.py) — مصر لها أنواعها، والسعودية
بلا تعريف حتى تُضاف حزمتها. والحساب (نسبة أو مبلغ) يجرى على الراتب الأساسي
الساري قبل شهر السريان لموظفي النوع المختار فقط.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from hr.models import Employee, EmployeeSalaryHistory, SalaryIncreaseDecision, SalaryIncreaseLine
from hr.services import (
    apply_salary_increase,
    approve_salary_increase,
    assign_default_components,
    salary_for_date,
)
from hr.tests import make_company, make_user


def make_employee(company, branch, code, contract_type="permanent", basic_salary="10000"):
    employee = Employee.objects.create(
        company=company,
        code=code,
        full_name_ar=f"موظف {code}",
        branch=branch,
        hire_date=datetime.date(2026, 1, 1),
        basic_salary=Decimal(basic_salary),
        contract_type=contract_type,
        currency=company.currency,
    )
    assign_default_components(employee)
    return employee


class SalaryIncreaseContractTypeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()
        cls.hr = make_user(cls.company, cls.branch, "hr_raise_type", "hr", cls.roles)
        cls.permanent = make_employee(cls.company, cls.branch, "E-PERM", "permanent", "10000")
        cls.fixed = make_employee(cls.company, cls.branch, "E-FIX", "fixed", "8000")
        cls.temporary = make_employee(cls.company, cls.branch, "E-TMP", "temporary", "6000")
        cls.part_time = make_employee(cls.company, cls.branch, "E-PART", "part_time", "4000")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.hr)

    def _body(self, **extra):
        body = {
            "title": "زيادة سنوية",
            "increase_type": "percent",
            "value": "10",
            "scope": "all",
            "employees": [],
            "effective_year": 2027,
            "effective_month": 1,
        }
        body.update(extra)
        return body

    def _decision(self, **extra):
        decision = SalaryIncreaseDecision.objects.create(
            company=self.company,
            created_by=self.hr,
            title="زيادة سنوية",
            increase_type=extra.pop("increase_type", "percent"),
            value=Decimal(extra.pop("value", "10")),
            scope=extra.pop("scope", "all"),
            contract_type=extra.pop("contract_type", ""),
            effective_year=extra.pop("effective_year", 2027),
            effective_month=extra.pop("effective_month", 1),
            **extra,
        )
        return decision

    def _apply(self, decision):
        approve_salary_increase(decision.pk, actor=self.admin)
        apply_salary_increase(decision.pk, actor=self.admin)

    def test_percent_applies_only_to_employees_of_the_selected_contract_type(self):
        decision = self._decision(contract_type="permanent", value="10")
        self._apply(decision)

        self.assertEqual(salary_for_date(self.permanent, datetime.date(2027, 1, 15)), Decimal("11000"))
        # أنواع أخرى: لا سجل راتب ولا سطر — لم تُمس.
        for employee in (self.fixed, self.temporary, self.part_time):
            self.assertFalse(employee.salary_history.exists(), employee.code)
            self.assertEqual(
                salary_for_date(employee, datetime.date(2027, 1, 15)), employee.basic_salary, employee.code
            )
        self.assertEqual(decision.lines.count(), 1)
        self.assertEqual(decision.lines.first().employee_id, self.permanent.pk)

    def test_fixed_amount_is_added_to_the_basic_salary_of_the_selected_type(self):
        decision = self._decision(contract_type="fixed", increase_type="fixed", value="500")
        self._apply(decision)

        self.assertEqual(salary_for_date(self.fixed, datetime.date(2027, 1, 15)), Decimal("8500"))
        self.assertEqual(salary_for_date(self.permanent, datetime.date(2027, 1, 15)), Decimal("10000"))
        line = decision.lines.get()
        self.assertEqual(line.previous_salary, Decimal("8000"))
        self.assertEqual(line.new_salary, Decimal("8500"))

    def test_applied_line_keeps_the_contract_type_it_was_computed_on(self):
        decision = self._decision(contract_type="permanent", value="10")
        self._apply(decision)
        self.assertEqual(decision.lines.get().contract_type, "permanent")

        # تغيير نوع عقد الموظف بعدين لا يغيّر ما وُثّق في القرار.
        # إعادة القراءة: القرار قد يكون طبّق الراتب الجديد في القاعدة، والنسخة
        # القديمة في الذاكرة تجعل حارس «لا تعدّل الراتب الأساسي مباشرة» يرفض.
        self.permanent.refresh_from_db()
        self.permanent.contract_type = "fixed"
        self.permanent.save(update_fields=("contract_type",))
        self.assertEqual(decision.lines.get().contract_type, "permanent")

    def test_decision_without_contract_type_covers_every_type_as_before(self):
        decision = self._decision(value="10")
        self._apply(decision)

        for employee in (self.permanent, self.fixed, self.temporary, self.part_time):
            self.assertTrue(employee.salary_history.exists(), employee.code)
        self.assertEqual(decision.lines.count(), 4)

    def test_excluded_employee_inside_the_type_is_skipped(self):
        other_permanent = make_employee(self.company, self.branch, "E-PERM2", "permanent", "12000")
        decision = self._decision(contract_type="permanent", value="10")
        decision.excluded_employees.add(self.permanent)
        self._apply(decision)

        self.assertFalse(self.permanent.salary_history.exists())
        self.assertEqual(decision.lines.count(), 1)
        self.assertEqual(decision.lines.get().employee_id, other_permanent.pk)

    def test_other_type_is_manual_selection_only(self):
        # «أخرى» بلا اختيار يدوي = رفض صريح، لا فلتر تلقائي.
        resp = self.client.post(
            "/api/hr/salary-increase-decisions/",
            self._body(scope="all", contract_type="other"),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("contract_type", resp.data)

    def test_other_type_applies_only_to_manually_selected_other_employees(self):
        resp = self.client.post(
            "/api/hr/salary-increase-decisions/",
            self._body(scope="list", contract_type="other", employees=[self.part_time.pk], value="5"),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        decision = SalaryIncreaseDecision.objects.get(pk=resp.data["id"])
        self._apply(decision)

        self.assertEqual(salary_for_date(self.part_time, datetime.date(2027, 1, 15)), Decimal("4200"))
        self.assertFalse(self.permanent.salary_history.exists())
        self.assertEqual(decision.lines.get().contract_type, "part_time")

    def test_other_type_rejects_a_named_contract_type_employee(self):
        resp = self.client.post(
            "/api/hr/salary-increase-decisions/",
            self._body(scope="list", contract_type="other", employees=[self.permanent.pk]),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("employees", resp.data)

    def test_manual_list_rejects_employee_outside_the_selected_type(self):
        resp = self.client.post(
            "/api/hr/salary-increase-decisions/",
            self._body(scope="list", contract_type="fixed", employees=[self.permanent.pk]),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("employees", resp.data)

    def test_unknown_contract_type_is_rejected(self):
        resp = self.client.post(
            "/api/hr/salary-increase-decisions/",
            self._body(contract_type="consultant"),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("contract_type", resp.data)

    def test_contract_types_endpoint_returns_the_egyptian_types(self):
        resp = self.client.get("/api/hr/salary-increase-decisions/contract-types/")
        self.assertEqual(resp.status_code, 200, resp.content)
        codes = [item["code"] for item in resp.data["contract_types"]]
        self.assertEqual(codes, ["permanent", "fixed", "temporary", "other"])
        self.assertEqual(resp.data["country"], "EG")

    def test_preview_computes_on_the_selected_type_without_writing_anything(self):
        resp = self.client.post(
            "/api/hr/salary-increase-decisions/preview/",
            self._body(contract_type="fixed", value="10"),
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["count"], 1)
        row = resp.data["rows"][0]
        self.assertEqual(row["employee"], self.fixed.pk)
        self.assertEqual(row["contract_type"], "fixed")
        self.assertEqual(row["previous_salary"], "8000.00")
        self.assertEqual(row["increase"], "800.00")
        self.assertEqual(row["new_salary"], "8800.00")
        self.assertEqual(resp.data["totals"]["increase"], "800.00")
        # معاينة فقط: لا قرار ولا سطر ولا سجل راتب.
        self.assertFalse(SalaryIncreaseDecision.objects.exists())
        self.assertFalse(SalaryIncreaseLine.objects.exists())
        self.assertFalse(EmployeeSalaryHistory.objects.exists())

    def test_preview_reports_a_later_salary_change_as_a_blocker(self):
        EmployeeSalaryHistory.objects.create(
            employee=self.fixed,
            effective_date=datetime.date(2027, 3, 1),
            previous_salary=Decimal("8000"),
            new_salary=Decimal("9000"),
            change_type=EmployeeSalaryHistory.ChangeType.ADJUSTMENT,
        )
        resp = self.client.post(
            "/api/hr/salary-increase-decisions/preview/",
            self._body(contract_type="fixed", value="10"),
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["blockers"]), 1)
        self.assertEqual(resp.data["blockers"][0]["employee"], self.fixed.pk)


class SaudiCompanyContractTypeTests(TestCase):
    """أنواع العقود من حزمة البلد: السعودية لها أنواعها الأربعة (P2).

    قبل P2 كانت الشركة السعودية بلا أنواع فلا ترى الفلتر ولا تقبله؛ الآن
    أنواعها في حزمتها: غير محدد المدة، محدد المدة، دوام جزئي، وأخرى.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company(country="SA", currency="SAR")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_saudi_company_lists_its_four_contract_types(self):
        resp = self.client.get("/api/hr/salary-increase-decisions/contract-types/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["country"], "SA")
        self.assertEqual(
            [(item["code"], item["name_ar"]) for item in resp.data["contract_types"]],
            [
                ("permanent", "غير محدد المدة"),
                ("fixed", "محدد المدة"),
                ("part_time", "دوام جزئي"),
                ("other", "أخرى"),
            ],
        )

    def test_saudi_company_can_scope_a_decision_by_contract_type(self):
        resp = self.client.post(
            "/api/hr/salary-increase-decisions/",
            {
                "title": "زيادة سنوية",
                "increase_type": "percent",
                "value": "10",
                "scope": "all",
                "contract_type": "permanent",
                "effective_year": 2027,
                "effective_month": 1,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_saudi_company_rejects_an_egyptian_only_type(self):
        """«موقت» نوع مصري ليس في الحزمة السعودية، فلا يُقبل لشركة سعودية."""
        resp = self.client.post(
            "/api/hr/salary-increase-decisions/",
            {
                "title": "زيادة سنوية",
                "increase_type": "percent",
                "value": "10",
                "scope": "all",
                "contract_type": "temporary",
                "effective_year": 2027,
                "effective_month": 1,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("contract_type", resp.data)
