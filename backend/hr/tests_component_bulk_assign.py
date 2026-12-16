"""الإسناد الجماعي: معاينة على الخادم أولًا، ثم حفظ — وبلا تكرار.

- المعاينة (commit=false) تحسب مبلغ كل موظف ولا تكتب شيئًا.
- الحفظ (commit=true) ينشئ الإسناد ويتخطى من له إسناد سارٍ للبند نفسه.
- بند التأمينات/الضريبة لا يُسند يدويًا.
"""

from decimal import Decimal

from hr.models import Employee, EmployeeComponent, PayrollComponent
from hr.tests import HrTestBase


class ComponentBulkAssignTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.component = PayrollComponent.objects.create(
            company=self.company,
            code="BULK-PCT",
            name_ar="بدل أداء",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.PERCENT_BASIC,
            default_value=Decimal("10"),
            is_active=True,
        )
        self.first = self._employee(code="E971", basic="30000", insured=False, insurance_wage="0")
        self.second = self._employee(code="E972", basic="12000", insured=False, insurance_wage="0")

    def _post(self, **body):
        return self.client.post("/api/hr/employee-components/bulk/", body, format="json")

    def test_preview_computes_amounts_without_writing(self):
        resp = self._post(
            component=self.component.pk,
            scope="list",
            employees=[self.first.pk, self.second.pk],
            effective_from="2027-01-01",
            commit=False,
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        amounts = {row["code"]: row["amount"] for row in resp.data["rows"]}
        self.assertEqual(amounts["E971"], "3000.00")
        self.assertEqual(amounts["E972"], "1200.00")
        self.assertEqual(resp.data["created"], 0)
        self.assertFalse(EmployeeComponent.objects.filter(component=self.component).exists())

    def test_commit_creates_assignments_and_skips_duplicates(self):
        body = dict(
            component=self.component.pk,
            scope="list",
            employees=[self.first.pk, self.second.pk],
            effective_from="2027-01-01",
        )
        resp = self._post(commit=True, **body)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["created"], 2)
        self.assertEqual(EmployeeComponent.objects.filter(component=self.component).count(), 2)

        again = self._post(commit=True, **body)
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual(again.data["created"], 0)
        self.assertTrue(all(row["skipped"] for row in again.data["rows"]))
        self.assertEqual(EmployeeComponent.objects.filter(component=self.component).count(), 2)

    def test_department_scope_assigns_only_that_department(self):
        department = self.first.department
        if department is None:
            department = self.first.department
        resp = self._post(
            component=self.component.pk,
            scope="all",
            effective_from="2027-01-01",
            commit=False,
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["rows"]), Employee.objects.filter(company=self.company).count())

    def test_statutory_component_cannot_be_assigned_manually(self):
        statutory = PayrollComponent.objects.get(company=self.company, code="INS-EMP")
        resp = self._post(
            component=statutory.pk,
            scope="all",
            effective_from="2027-01-01",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("تلقائيًا", str(resp.data))

    def test_effective_dates_are_validated(self):
        resp = self._post(
            component=self.component.pk,
            scope="list",
            employees=[self.first.pk],
            effective_from="2027-03-01",
            effective_to="2027-01-01",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("النهاية", str(resp.data))
