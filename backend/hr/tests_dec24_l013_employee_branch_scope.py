"""L-013 (الشق الثاني): موظف فرع آخر لا يظهر لمستخدم مقيّد بفرع.

العيب كما ورد في الفهرس: «قفل صامت لمستخدم بلا فرع/فرع مخالف، وصفوف بلا
فرع تظهر في كل فرع (موظف بلا فرع ينشر راتبه لكل فروع HR)».

الشق الأول (القفل الصامت) اتصلح ١٨ ديسمبر: `branch_from_request` و
`BranchScopedMixin.apply_branch_filter` يرفعان 403 صريحًا بدل `qs.none()`.

والشق الثاني — «موظف بلا فرع» — **غير ممكن في السكيما**: `Employee.branch`
إلزامي (NOT NULL)، فالسجل بلا فرع لا يُنشأ أصلًا. البند بهذا الشق انتهى
بانتهاء السكيما، لا بإصلاح كود. اللي يبقى محروسًا هنا هو عزل الفرع نفسه:
موظف فرع آخر — وراتبه وسجله — لا يظهر ولا يُفتح لمستخدم مقيّد بفرع،
وصاحب «كل الفروع» يرى الكل.

ويبقى `branch_scope_include_null = False` على `EmployeeViewSet` وسجلات
الموظف التابعة كحزام أمان: لو صار فرع الموظف اختياريًا يومًا ما، لا يعود
سجل على مستوى الشركة يظهر لكل فروع الشركة تلقائيًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Branch, User
from hr.models import Employee
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role
from retail.tests import make_company

EMPLOYEES_URL = "/api/hr/employees/"


class EmployeeBranchScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")

        def employee(code, name, branch):
            return Employee.objects.create(
                company=cls.company,
                code=code,
                full_name_ar=name,
                branch=branch,
                hire_date=datetime.date(2025, 1, 1),
                basic_salary=Decimal("10000"),
                currency=cls.company.currency,
            )

        cls.employee_branch1 = employee("E1", "موظف الفرع الأول", cls.branch)
        cls.employee_branch2 = employee("E2", "موظف الفرع التاني", cls.branch2)

        # مسؤول موارد بشرية في فرع واحد، يملك مشاهدة الملف ومشاهدة المرتبات.
        hr_role = Role.objects.create(company=cls.company, code="l013_hr_branch", name_ar="موارد بشرية فرع")
        for action in ("view", "view_payroll"):
            RolePermission.objects.create(
                role=hr_role,
                permission=Permission.objects.get(module__code="hr", action=action),
            )
        cls.hr_user = User.objects.create_user(
            username="hr-branch-1",
            password="pass12345",
            role=User.Role.VIEWER,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.hr_user, hr_role, cls.company, cls.branch)

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def _employee_ids(self, user, params=None):
        resp = self._client(user).get(EMPLOYEES_URL, params or {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        return {row["id"] for row in rows}

    def test_branch_user_sees_only_his_branch_employees(self):
        ids = self._employee_ids(self.hr_user)
        self.assertIn(self.employee_branch1.pk, ids)
        self.assertNotIn(self.employee_branch2.pk, ids)

    def test_company_wide_user_sees_every_branch(self):
        # بلا ترويسة/بارامتر، الفرع النشط هو فرع المستخدم نفسه؛ «كل الفروع»
        # تُطلب صراحةً (?branch=all) — نفس سلوك branch_from_request.
        ids = self._employee_ids(self.admin, {"branch": "all"})
        self.assertIn(self.employee_branch1.pk, ids)
        self.assertIn(self.employee_branch2.pk, ids)

    def test_branch_user_cannot_open_another_branch_employee(self):
        resp = self._client(self.hr_user).get(f"{EMPLOYEES_URL}{self.employee_branch2.pk}/", format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
