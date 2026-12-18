"""تحقق اسم السنة المالية الفريد داخل الشركة عبر API."""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from core.tests_branch_scoping import make_company
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


class FiscalYearNameUniqueTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _body(self, name):
        return {"name": name, "start_date": "2090-01-01", "end_date": "2090-12-31"}

    def test_duplicate_name_returns_400(self):
        existing = self.company.fiscal_years.first()
        response = self.client.post("/api/core/fiscal-years/", self._body(existing.name), format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(
            response.data["name"][0],
            "يوجد سنة مالية بنفس الاسم في هذه الشركة — اختر اسمًا مختلفًا.",
        )

    def test_new_name_returns_201(self):
        response = self.client.post("/api/core/fiscal-years/", self._body("اسم جديد"), format="json")
        self.assertEqual(response.status_code, 201, response.content)

    def test_same_name_is_allowed_in_another_company(self):
        shared_name = "اسم مشترك"
        created = self.client.post("/api/core/fiscal-years/", self._body(shared_name), format="json")
        self.assertEqual(created.status_code, 201, created.content)

        other_company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        activate_core_modules(other_company)
        roles = seed_default_roles(other_company)
        other_branch = other_company.branches.filter(is_main=True).first()
        other_admin = User.objects.create_user(
            username="other-company-admin",
            password="pass1234",
            role=User.Role.ADMIN,
            company=other_company,
            branch=other_branch,
        )
        assign_role(other_admin, roles["admin"], other_company, other_branch)
        other_client = APIClient()
        other_client.force_authenticate(user=other_admin)

        response = other_client.post("/api/core/fiscal-years/", self._body(shared_name), format="json")
        self.assertEqual(response.status_code, 201, response.content)

    def test_update_to_taken_name_returns_400(self):
        taken = self.client.post("/api/core/fiscal-years/", self._body("اسم مأخوذ"), format="json")
        self.assertEqual(taken.status_code, 201, taken.content)
        target = self.client.post(
            "/api/core/fiscal-years/",
            {"name": "اسم الهدف", "start_date": "2091-01-01", "end_date": "2091-12-31"},
            format="json",
        )
        self.assertEqual(target.status_code, 201, target.content)

        response = self.client.patch(
            f"/api/core/fiscal-years/{target.data['id']}/",
            {"name": "اسم مأخوذ"},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)

    def test_update_without_changing_name_returns_200(self):
        created = self.client.post("/api/core/fiscal-years/", self._body("اسم ثابت"), format="json")
        self.assertEqual(created.status_code, 201, created.content)

        response = self.client.patch(
            f"/api/core/fiscal-years/{created.data['id']}/",
            {"name": "اسم ثابت"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
