"""فرز ١٦ ديسمبر — كيان بلا فرع = على مستوى الشركة: الكتابة تحتاج صلاحية كل الفروع.

بندان: ٤/٥ (إدارة بلا فرع) و٤/١ (فئات الأصول). لكل بند: مستخدم مقيّد
بفرع يُرفض 403، وصاحب صلاحية كل الفروع يمرّ (تأكيد عدم المنع الزائد).
"""

from django.test import TestCase
from rest_framework.test import APIClient

from assets.models import AssetCategory
from core.models import User
from hr.models import Department
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role
from retail.tests import make_company


def branch_user(company, branch, module_code, username):
    """مستخدم مقيّد بفرع واحد بكل صلاحيات موديول، بلا branch_all."""
    role = Role.objects.create(company=company, code=f"{module_code}_{username}", name_ar=f"{module_code} {username}")
    for perm in Permission.objects.filter(module__code=module_code):
        if perm.action == "branch_all":
            continue
        RolePermission.objects.create(role=role, permission=perm)
    user = User.objects.create_user(
        username=username,
        password="pass1234",
        role=User.Role.HR if module_code == "hr" else User.Role.ACCOUNTANT,
        company=company,
        branch=branch,
    )
    assign_role(user, role, company, branch)
    return user


class CompanyWideDepartmentWriteTests(TestCase):
    """بند ٤/٥ — إدارة بلا فرع لا يعدّلها مستخدم مقيّد بفرع."""

    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.dept = Department.objects.create(company=self.company, code="CW-D1", name_ar="إدارة مركزية", branch=None)
        self.worker = branch_user(self.company, self.branch, "hr", "hr_limited")

    def _patch(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client.patch(f"/api/hr/departments/{self.dept.pk}/", {"name_ar": "اسم جديد"}, format="json")

    def test_branch_limited_user_cannot_edit_company_wide_department(self):
        self.assertEqual(self._patch(self.worker).status_code, 403)

    def test_branch_limited_user_cannot_delete_company_wide_department(self):
        client = APIClient()
        client.force_authenticate(user=self.worker)
        self.assertEqual(client.delete(f"/api/hr/departments/{self.dept.pk}/").status_code, 403)
        self.assertTrue(Department.objects.filter(pk=self.dept.pk).exists())

    def test_company_wide_user_still_edits(self):
        resp = self._patch(self.admin)
        self.assertEqual(resp.status_code, 200, getattr(resp, "content", b"")[:300])


class CompanyWideAssetCategoryWriteTests(TestCase):
    """بند ٤/١ — فئات الأصول كيان شركة: مستخدم فرعي لا ينشئ/يعدّل/يعطّل."""

    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.worker = branch_user(self.company, self.branch, "assets", "assets_limited")
        self.category = AssetCategory.objects.filter(company=self.company).first()
        if self.category is None:
            self.category = AssetCategory.objects.create(company=self.company, code="CW-A1", name_ar="فئة")

    def test_branch_limited_user_cannot_edit_category(self):
        client = APIClient()
        client.force_authenticate(user=self.worker)
        resp = client.patch(f"/api/assets/categories/{self.category.pk}/", {"name_ar": "تعديل مرفوض"}, format="json")
        self.assertEqual(resp.status_code, 403, getattr(resp, "content", b"")[:300])

    def test_branch_limited_user_cannot_create_category(self):
        client = APIClient()
        client.force_authenticate(user=self.worker)
        resp = client.post("/api/assets/categories/", {"code": "CW-A2", "name_ar": "فئة جديدة"}, format="json")
        self.assertEqual(resp.status_code, 403, getattr(resp, "content", b"")[:300])

    def test_company_wide_user_still_edits_category(self):
        client = APIClient()
        client.force_authenticate(user=self.admin)
        resp = client.patch(f"/api/assets/categories/{self.category.pk}/", {"name_ar": "تعديل مسموح"}, format="json")
        self.assertEqual(resp.status_code, 200, getattr(resp, "content", b"")[:300])
