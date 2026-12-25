"""تحذير تكرار اسم المورد (2026-12-13) — تحذير لا منع، مع تأكيد صريح."""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_core_modules
from partners.models import Supplier
from permissions.services import assign_role, seed_default_roles


class SupplierDuplicateNameTests(TestCase):
    def setUp(self):
        company = create_company_with_setup(name="شركة موردين", currency_code="EGP", country="EG")
        seed_default_chart(company)
        activate_core_modules(company)
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="sup-admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(self.user, roles["admin"], company, branch)
        self.company = company
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        Supplier.objects.create(company=company, name="شركة تجريبية للعرض")

    def test_duplicate_name_needs_confirmation(self):
        resp = self.client.post("/api/partners/suppliers/", {"name": "شركة تجريبية للعرض"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("name", resp.data)
        self.assertEqual(Supplier.objects.filter(company=self.company, name="شركة تجريبية للعرض").count(), 1)

    def test_duplicate_name_accepted_with_confirmation(self):
        resp = self.client.post(
            "/api/partners/suppliers/",
            {"name": "شركة تجريبية للعرض", "confirm_duplicate_name": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Supplier.objects.filter(company=self.company, name="شركة تجريبية للعرض").count(), 2)

    def test_different_name_is_not_warned(self):
        resp = self.client.post("/api/partners/suppliers/", {"name": "شركة الفجر"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_text_false_is_not_a_confirmation(self):
        """النص "false" ليس تأكيدًا لتكرار الاسم — bool("false") كانت تقبله."""
        for raw in ("false", " FALSE ", "0", "no"):
            resp = self.client.post(
                "/api/partners/suppliers/",
                {"name": "شركة تجريبية للعرض", "confirm_duplicate_name": raw},
                format="json",
            )
            self.assertEqual(resp.status_code, 400, (raw, resp.content))
        self.assertEqual(Supplier.objects.filter(company=self.company, name="شركة تجريبية للعرض").count(), 1)

    def test_text_true_is_a_confirmation(self):
        resp = self.client.post(
            "/api/partners/suppliers/",
            {"name": "شركة تجريبية للعرض", "confirm_duplicate_name": "true"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
