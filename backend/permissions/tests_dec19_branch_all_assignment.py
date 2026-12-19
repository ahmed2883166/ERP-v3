"""M-029 — دور «كل الفروع» لا يُسند على فرع، ودور المدير على مستوى الشركة.

get_user_permissions توسّع **كل** أدوار صاحب core:branch_all على كل
الفروع، فإسناد هذا الدور لفرع واحد كان يمنح صاحبه صلاحياته في فروع لا
يديرها. الآن: دور المدير عند إنشاء الشركة يُسند بلا فرع، والشاشة ترفض
إسناد أي دور فيه core:branch_all على فرع.
"""

from django.test import TestCase
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from permissions.models import UserRole
from permissions.services import PermissionEscalation, assign_role, seed_default_roles


class BranchAllAssignmentTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        self.branch = self.company.branches.filter(is_main=True).first()
        self.roles = seed_default_roles(self.company)
        self.client = APIClient()

    def test_company_creation_assigns_the_admin_role_company_wide(self):
        owner = self.company.owner
        self.assertIsNotNone(owner)
        assignment = UserRole.objects.get(user=owner, role=self.roles["admin"], company=self.company)
        self.assertIsNone(assignment.branch_id)
        # الحساب نفسه يبقى على فرعه — الفرع لم يُلغَ، الإسناد وحده عام.
        self.assertEqual(owner.branch_id, self.branch.pk)

    def test_assigning_branch_all_role_to_a_branch_is_refused(self):
        user = User.objects.create_user(username="branch-admin", password="x", company=self.company, branch=self.branch)
        with self.assertRaises(PermissionEscalation):
            assign_role(user, self.roles["admin"], self.company, self.branch, actor=self.company.owner)

    def test_api_refuses_branch_scoped_branch_all_assignment(self):
        user = User.objects.create_user(
            username="branch-admin2", password="x", company=self.company, branch=self.branch
        )
        # توكن حقيقي لا force_authenticate: رفض صنف صلاحيات تحت
        # force_authenticate بيطلع 401 (DRF يعتبر الطلب غير مُصادَق لأن
        # successful_authenticator فاضي)، وبالتوكن بيطلع 403 زي العميل الحقيقي.
        token, _created = Token.objects.get_or_create(user=self.company.owner)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
        resp = self.client.post(
            "/api/permissions/user-roles/",
            {"user": user.pk, "role": self.roles["admin"].pk, "branch": self.branch.pk},
            format="json",
        )
        self.assertIn(resp.status_code, (400, 403), resp.content)
        self.assertFalse(UserRole.objects.filter(user=user, role=self.roles["admin"], branch=self.branch).exists())
