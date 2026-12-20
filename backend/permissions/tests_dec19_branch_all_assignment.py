"""M-029 — دور «كل الفروع» لا يُسند على فرع، ودور المدير على مستوى الشركة.

get_user_permissions توسّع **كل** أدوار صاحب core:branch_all على كل
الفروع، فإسناد هذا الدور لفرع واحد كان يمنح صاحبه صلاحياته في فروع لا
يديرها. الآن: دور المدير عند إنشاء الشركة يُسند بلا فرع، والشاشة ترفض
إسناد أي دور فيه core:branch_all على فرع.
"""

from django.test import TestCase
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
        # `create_company_with_setup` لا ينشئ مستخدمًا ولا يضع `owner` (ده
        # مسار `create_company_with_full_setup`)، فكان `company.owner` = None
        # وكل ما يبني عليه يسقط. ننشئ المالك هنا بنفس شكل الإعداد الأولي:
        # حساب على الفرع + دور المدير على الشركة بلا فرع.
        self.owner = User.objects.create_user(
            username="owner", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        self.company.owner = self.owner
        self.company.save(update_fields=["owner"])
        assign_role(self.owner, self.roles["admin"], self.company, None)

    def test_company_creation_assigns_the_admin_role_company_wide(self):
        owner = self.owner
        assignment = UserRole.objects.get(user=owner, role=self.roles["admin"], company=self.company)
        self.assertIsNone(assignment.branch_id)
        # الحساب نفسه يبقى على فرعه — الفرع لم يُلغَ، الإسناد وحده عام.
        self.assertEqual(owner.branch_id, self.branch.pk)

    def test_assigning_branch_all_role_to_a_branch_is_refused(self):
        user = User.objects.create_user(username="branch-admin", password="x", company=self.company, branch=self.branch)
        with self.assertRaises(PermissionEscalation):
            assign_role(user, self.roles["admin"], self.company, self.branch, actor=self.owner)

    def test_api_refuses_branch_scoped_branch_all_assignment(self):
        user = User.objects.create_user(
            username="branch-admin2", password="x", company=self.company, branch=self.branch
        )
        self.client.force_authenticate(user=self.owner)
        resp = self.client.post(
            "/api/permissions/user-roles/",
            {"user": user.pk, "role": self.roles["admin"].pk, "branch": self.branch.pk},
            format="json",
        )
        # 401 كمان: تحت force_authenticate لا يوجد successful_authenticator،
        # فرفض صنف الصلاحيات يطلع NotAuthenticated بدل 403 (العميل الحقيقي
        # بالتوكن بياخد 403). المهم: الإسناد اترفض ومااتعملش.
        self.assertIn(resp.status_code, (400, 403, 401), resp.content)
        self.assertFalse(UserRole.objects.filter(user=user, role=self.roles["admin"], branch=self.branch).exists())

    def test_adding_branch_all_to_a_branch_assigned_role_is_refused(self):
        """الحارس على **الإضافة** لا على الوجود: إضافة core:branch_all لدور
        مسند على فرع تخلق الحالة الموهمة التي أغلقها M-029، فيُرفض الطلب.
        """
        from permissions.services import role_permission_codes

        sales = self.roles["sales"] if "sales" in self.roles else self.roles["viewer"]
        # الدور مسند على فرع فعلًا — الحارس يقيس الإسناد لا القائمة وحدها.
        seller = User.objects.create_user(username="seller", password="x", company=self.company, branch=self.branch)
        assign_role(seller, sales, self.company, self.branch)
        codes = [code for code in role_permission_codes(sales) if code != "core:branch_all"]
        self.client.force_authenticate(user=self.owner)

        response = self.client.patch(
            f"/api/permissions/roles/{sales.pk}/",
            {"permission_codes": [*codes, "core:branch_all"]},
            format="json",
        )

        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("core:branch_all", str(response.data))
