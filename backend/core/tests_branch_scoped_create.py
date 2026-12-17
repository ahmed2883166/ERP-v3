"""الإنشاء في ViewSet محدود بفرع: الفرع يُملأ ولا يُقبل فرع آخر.

الثغرة: BranchScopedMixin كان يفلتر القراءة بالفرع فقط، ومسار إنشاء لا
يمر بـfill_branch كان يقبل طلبًا بلا فرع — فيُنشأ السجل بلا فرع، والسجل
بلا فرع يظهر في كل الفروع. فمستخدم محدود بفرع كان ينشئ سجلات تظهر عند
الفروع كلها.

المحمي هنا: الإنشاء من مستخدم محدود بفرع يأخذ فرعه تلقائيًا، ويُرفض له
فرع آخر، ويبقى صاحب كل الفروع قادرًا على إنشاء سجل على مستوى الشركة.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Branch, User
from core.tests_branch_scoping import make_company
from hr.models import Department
from modules.services import activate_module
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role

BRANCH_CREATE_PERMISSIONS = [
    ("core", "view"),
    ("hr", "view"),
    ("hr", "create"),
    ("hr", "edit"),
]


def _make_role(company, code, name_ar, pairs):
    role = Role.objects.create(company=company, code=code, name_ar=name_ar)
    for module_code, action in pairs:
        permission = Permission.objects.get(module__code=module_code, action=action)
        RolePermission.objects.create(role=role, permission=permission)
    return role


class BranchScopedCreateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.main_branch, cls.admin = make_company()
        activate_module(cls.company, "hr")
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        role = _make_role(cls.company, "hr_clerk", "كاتب موارد بشرية", BRANCH_CREATE_PERMISSIONS)
        cls.clerk = User.objects.create_user(
            username="hr-clerk",
            password="pass12345",
            role=User.Role.VIEWER,
            company=cls.company,
            branch=cls.branch2,
        )
        assign_role(cls.clerk, role, cls.company, cls.branch2)

    def setUp(self):
        self.clerk_client = APIClient()
        self.clerk_client.force_authenticate(user=self.clerk)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.branch2.refresh_from_db()

    def test_branch_user_create_fills_own_branch(self):
        resp = self.clerk_client.post("/api/hr/departments/", {"code": "D1", "name_ar": "قسم أول"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        department = Department.objects.get(pk=resp.data["id"])
        self.assertEqual(department.branch_id, self.branch2.pk)

    def test_branch_user_cannot_create_in_another_branch(self):
        resp = self.clerk_client.post(
            "/api/hr/departments/",
            {"code": "D2", "name_ar": "قسم ثانٍ", "branch": self.main_branch.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(Department.objects.filter(company=self.company, code="D2").exists())

    def test_branch_user_null_branch_is_filled_not_kept(self):
        resp = self.clerk_client.post(
            "/api/hr/departments/",
            {"code": "D3", "name_ar": "قسم ثالث", "branch": None},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        department = Department.objects.get(pk=resp.data["id"])
        self.assertEqual(department.branch_id, self.branch2.pk)

    def test_branch_user_list_does_not_show_other_branch(self):
        Department.objects.create(company=self.company, code="A", name_ar="قسم أ", branch=self.branch2)
        Department.objects.create(company=self.company, code="B", name_ar="قسم ب", branch=self.main_branch)
        resp = self.clerk_client.get("/api/hr/departments/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        self.assertEqual({row["code"] for row in rows}, {"A"})

    def test_company_admin_can_create_company_wide_record(self):
        """صاحب كل الفروع يبقى حرًا: سجل على مستوى الشركة (بلا فرع)."""
        resp = self.admin_client.post("/api/hr/departments/", {"code": "ALL", "name_ar": "قسم الشركة"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        department = Department.objects.get(pk=resp.data["id"])
        self.assertIsNone(department.branch_id)
