"""fixes29 wave6 — cheques: فرع الشيك ظاهر في الـAPI للقراءة."""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles

from .models import Cheque


class ChequeBranchFieldTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة الشيكات", currency_code="EGP", country="EG")
        activate_core_modules(cls.company)
        roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.user = User.objects.create_user(
            username="chq_admin", password="x", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.user, roles["admin"], cls.company, cls.branch)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_branch_and_branch_name_are_exposed_read_only(self):
        cheque = Cheque.objects.create(
            company=self.company,
            branch=self.branch,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="CHQ-1",
            bank_name="بنك",
            amount=Decimal("1000"),
            issue_date="2026-01-01",
            due_date="2026-02-01",
        )
        resp = self.client.get(f"/api/cheques/cheques/{cheque.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["branch"], self.branch.pk)
        self.assertEqual(resp.data["branch_name"], self.branch.name)
