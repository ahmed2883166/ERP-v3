"""مراجعة 16 ديسمبر — البند ٦/٥: كيان الشركة (الاسم/الرقم الضريبي/العنوان)
يُعدَّل من مستخدم فرعي.

بيانات الشركة تظهر في ترويسة كل مستند وأساس كل إقرار لكل الفروع، فتعديلها
يحتاج صلاحية عامة غير مقيّدة بفرع — لا core:manage من دور فرعي.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Branch, User
from core.tests_branch_scoping import make_company
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role


def _role_with(company, code, pairs):
    role = Role.objects.create(company=company, code=code, name_ar=code)
    for module_code, action in pairs:
        permission = Permission.objects.get(module__code=module_code, action=action)
        RolePermission.objects.create(role=role, permission=permission)
    return role


class CompanyEntityWriteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.main_branch, cls.admin = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        # مدير فرع: core:manage كاملة لكن مقيدة بفرع واحد.
        branch_role = _role_with(
            cls.company,
            "branch_manager",
            [("core", "view"), ("core", "manage"), ("modules", "view")],
        )
        cls.branch_user = User.objects.create_user(
            username="branch-manager",
            password="pass12345",
            role=User.Role.VIEWER,
            company=cls.company,
            branch=cls.branch2,
        )
        assign_role(cls.branch_user, branch_role, cls.company, cls.branch2)

    def setUp(self):
        self.client = APIClient()

    def _patch(self, user, **fields):
        self.client.force_authenticate(user=user)
        return self.client.patch(f"/api/core/companies/{self.company.pk}/", fields, format="json")

    def test_branch_user_cannot_edit_the_company_entity(self):
        resp = self._patch(self.branch_user, name="اسم مغيّر", tax_number="123456789")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.company.refresh_from_db()
        self.assertNotEqual(self.company.name, "اسم مغيّر")
        self.assertNotEqual(self.company.tax_number, "123456789")

    def test_company_admin_can_edit_the_company_entity(self):
        resp = self._patch(self.admin, tax_number="123456789")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.company.refresh_from_db()
        self.assertEqual(self.company.tax_number, "123456789")


class CompanyLogoGuardTests(CompanyEntityWriteTests):
    """الشعار جزء من كيان الشركة: يظهر في ترويسة كل مستند لكل الفروع."""

    def _upload(self, user):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.force_authenticate(user=user)
        png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
            b"\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        return self.client.post(
            f"/api/core/companies/{self.company.pk}/logo/",
            {"file": SimpleUploadedFile("logo.png", png, content_type="image/png")},
            format="multipart",
        )

    def test_branch_user_cannot_change_the_company_logo(self):
        resp = self._upload(self.branch_user)
        self.assertEqual(resp.status_code, 403, resp.content)
        self.company.refresh_from_db()
        self.assertFalse(bool(self.company.logo))

    def test_company_admin_can_change_the_company_logo(self):
        resp = self._upload(self.admin)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.company.refresh_from_db()
        self.assertTrue(bool(self.company.logo))
