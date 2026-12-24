"""الإسناد الجماعي بنطاقات الدرجة الوظيفية والمسمى الوظيفي والفرع.

الدرجة تُقرأ من المسمى (Employee.position.grade)، فالموظف بلا مسمى لا يدخل
نطاق درجة. الفرع نطاق إضافي فوق حماية الفروع القائمة.
"""

from decimal import Decimal

from core.models import Branch
from hr.models import Department, EmployeeComponent, JobGrade, JobPosition, PayrollComponent
from hr.tests import HrTestBase


class ComponentBulkAssignScopeTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.component = PayrollComponent.objects.create(
            company=self.company,
            code="SCOPE-FIX",
            name_ar="بدل انتقال",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("250"),
            is_active=True,
        )
        self.dept = Department.objects.create(company=self.company, code="D-S1", name_ar="المبيعات")
        self.other_dept = Department.objects.create(company=self.company, code="D-S2", name_ar="المخازن")
        self.grade = JobGrade.objects.create(company=self.company, code="G-S1", name_ar="الدرجة الأولى")
        self.pos = JobPosition.objects.create(
            company=self.company,
            code="P-S1",
            name_ar="بائع",
            department=self.dept,
            grade=self.grade,
        )
        self.other_pos = JobPosition.objects.create(
            company=self.company,
            code="P-S2",
            name_ar="أمين مخزن",
            department=self.other_dept,
        )
        self.graded = self._employee(code="SC1", basic="10000", insured=False, insurance_wage="0")
        self.graded.department = self.dept
        self.graded.position = self.pos
        self.graded.save()
        self.ungraded = self._employee(code="SC2", basic="9000", insured=False, insurance_wage="0")
        self.ungraded.department = self.other_dept
        self.ungraded.position = self.other_pos
        self.ungraded.save()
        self.second_branch = Branch.objects.create(company=self.company, name="فرع الإسناد")
        self.nopos = self._employee(code="SC3", basic="8000", insured=False, insurance_wage="0")
        self.nopos.branch = self.second_branch
        self.nopos.save()

    def _post(self, **body):
        return self.client.post("/api/hr/employee-components/bulk/", body, format="json")

    def test_grade_scope_targets_only_positions_of_that_grade(self):
        resp = self._post(
            component=self.component.pk,
            scope="grade",
            grade=self.grade.pk,
            effective_from="2027-02-01",
            commit=True,
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        codes = set(EmployeeComponent.objects.filter(component=self.component).values_list("employee__code", flat=True))
        self.assertEqual(codes, {"SC1"})

    def test_position_scope_targets_that_position_only(self):
        resp = self._post(
            component=self.component.pk,
            scope="position",
            position=self.other_pos.pk,
            effective_from="2027-02-01",
            commit=True,
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        codes = set(EmployeeComponent.objects.filter(component=self.component).values_list("employee__code", flat=True))
        self.assertEqual(codes, {"SC2"})

    def test_branch_scope_targets_that_branch_only(self):
        resp = self._post(
            component=self.component.pk,
            scope="branch",
            branch=self.second_branch.pk,
            effective_from="2027-02-01",
            commit=True,
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        codes = set(EmployeeComponent.objects.filter(component=self.component).values_list("employee__code", flat=True))
        self.assertEqual(codes, {"SC3"})

    def test_missing_scope_parameter_is_rejected(self):
        for body in ({"scope": "grade"}, {"scope": "position"}, {"scope": "branch"}):
            resp = self._post(component=self.component.pk, effective_from="2027-02-01", **body)
            self.assertEqual(resp.status_code, 400, (body, resp.content))
        self.assertFalse(EmployeeComponent.objects.filter(component=self.component).exists())
