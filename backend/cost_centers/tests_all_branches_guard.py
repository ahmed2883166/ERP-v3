"""حارس «كل الفروع» على كتابة مراكز التكلفة (بند في مراجعة ERP-v3).

مراكز التكلفة بُعد تحليلي للشركة كلها (بلا حقل فرع)، وكانت كتابتها
تكفيها cost_centers:create/edit/delete وحدها — فمدير فرع واحد ينشئ
مركزًا يعمل به كل فرع. الآن الكتابة تحتاج صلاحية كل الفروع كأكواد
الضرائب والإعدادات المحاسبية، والقراءة تبقى كما هي.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from cost_centers.models import CostCenter
from modules.services import activate_core_modules
from permissions.services import assign_role, get_user_permissions, seed_default_roles

CENTERS_URL = "/api/cost_centers/cost-centers/"


class CostCenterAllBranchesGuardTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة المراكز", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.admin = self._user("admin", self.branch, self.roles["admin"], User.Role.ADMIN)
        # محاسب فرع: عنده cost_centers:create/edit بلا صلاحية كل الفروع.
        self.accountant = self._user("acc2", self.other_branch, self.roles["accountant"], User.Role.ACCOUNTANT)
        self.client = APIClient()
        self.center = CostCenter.objects.create(company=self.company, code="CC1", name="مركز الشركة")

    def _user(self, username, branch, role, role_field):
        user = User.objects.create_user(
            username=username, password="x", role=role_field, company=self.company, branch=branch
        )
        assign_role(user, role, self.company, branch)
        return user

    def test_branch_accountant_has_cost_center_write_but_not_branch_all(self):
        perms = get_user_permissions(self.accountant, self.company, self.other_branch)
        self.assertIn("cost_centers:create", perms)
        self.assertNotIn("branch:all", perms)

    def test_branch_accountant_can_read_cost_centers(self):
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.get(CENTERS_URL)
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_branch_accountant_cannot_create_cost_center(self):
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(CENTERS_URL, {"code": "CC2", "name": "مركز فرعي"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("كل الفروع", str(resp.data["detail"]))
        self.assertFalse(CostCenter.objects.filter(code="CC2").exists())

    def test_branch_accountant_cannot_edit_or_delete_cost_center(self):
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.patch(f"{CENTERS_URL}{self.center.pk}/", {"name": "اسم معدل"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        resp = self.client.delete(f"{CENTERS_URL}{self.center.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.center.refresh_from_db()
        self.assertEqual(self.center.name, "مركز الشركة")

    def test_admin_can_still_write(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(CENTERS_URL, {"code": "CC3", "name": "مركز جديد"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.patch(f"{CENTERS_URL}{resp.data['id']}/", {"name": "مركز معدل"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
