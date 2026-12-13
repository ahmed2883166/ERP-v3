"""شاشة القيد الافتتاحي تنادي ?branch=company — يجب أن تُقبل لا أن تُرفض 400."""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


class OpeningEntryCompanyScopeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة افتتاحي")
        activate_core_modules(self.company)
        from accounting.services import seed_default_chart

        seed_default_chart(self.company)
        roles = seed_default_roles(self.company)
        branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin",
            password="pass1234",
            role=User.Role.ADMIN,
            company=self.company,
            branch=branch,
        )
        assign_role(self.user, roles["admin"], self.company, branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_company_scope_query_param_is_accepted(self):
        resp = self.client.get("/api/accounting/opening-entry/?branch=company")
        self.assertIn(resp.status_code, (200, 201), resp.content)
        self.assertEqual(resp.data.get("scope"), "company")

    def test_company_scope_entry_still_posts(self):
        resp = self.client.post(
            "/api/accounting/opening-entry/",
            {
                "entry_date": str(datetime.date.today()),
                "lines": [
                    {"account": "1200", "debit": "1000", "credit": "0"},
                    {"account": "3100", "debit": "0", "credit": "1000"},
                ],
            },
            format="json",
        )
        self.assertIn(resp.status_code, (200, 201), resp.content)
