"""م١١ — قائمة المستخدمين ليست للمشاهد (قرار أحمد ٣٠/١٢/٢٠٢٦).

المشاهد كان يقرأ ``/api/users/`` بـ200 (بأسماء الزملاء) لأن القائمة مبنية
على ``core:view``، و«مشاهدة فقط» تأخذ كل صلاحيات العرض. القرار: القائمة
لمدير النظام ومسؤول الموارد البشرية فقط، والحجب في الـendpoint نفسه لا في
الواجهة وحدها.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import get_company_menus
from permissions.services import assign_role, seed_default_roles

URL = "/api/core/users/"


class ViewerUsersListTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = self._user("admin_x", User.Role.ADMIN, roles)
        self.viewer = self._user("viewer_x", User.Role.VIEWER, roles)
        self.hr = self._user("hr_x", User.Role.HR, roles)

    def _user(self, username, role, roles):
        user = User.objects.create_user(
            username=username, password="pass1234", role=role, company=self.company, branch=self.branch
        )
        assign_role(user, roles[role], self.company, self.branch)
        return user

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_viewer_cannot_list_users(self):
        response = self._client(self.viewer).get(f"{URL}?company={self.company.pk}")
        self.assertEqual(response.status_code, 403, response.content)
        self.assertIn("مدير النظام", response.json()["detail"])

    def test_accountant_cannot_list_users(self):
        """قرار ٢/١: القائمة للمدير وإدارة المستخدمين فقط، لا لكل من يملك core:view."""
        accountant = self._user("acc_x", User.Role.ACCOUNTANT, seed_default_roles(self.company))
        response = self._client(accountant).get(f"{URL}?company={self.company.pk}")
        self.assertEqual(response.status_code, 403, response.content)

    def test_manager_and_hr_can_list_users(self):
        for user in (self.admin, self.hr):
            response = self._client(user).get(f"{URL}?company={self.company.pk}")
            self.assertEqual(response.status_code, 200, f"{user.username}: {response.content}")

    def test_users_menu_is_hidden_from_viewer(self):
        """البند نفسه يختفي من قائمة المشاهد، لا الشاشة وحدها."""
        viewer_paths = {item["path"] for item in get_company_menus(self.company, user=self.viewer)}
        self.assertNotIn("/users", viewer_paths, "بند المستخدمين لا يظهر للمشاهد")
        admin_paths = {item["path"] for item in get_company_menus(self.company, user=self.admin)}
        self.assertIn("/users", admin_paths, "المدير يرى البند كما كان")
