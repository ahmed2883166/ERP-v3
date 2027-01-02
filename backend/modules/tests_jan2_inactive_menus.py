from django.test import TestCase
from rest_framework.test import APIClient
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from permissions.services import assign_role, seed_default_roles
from modules.services import activate_core_modules


class InactiveMenusEndpointTests(TestCase):
    def test_endpoint_returns_200_for_a_fresh_company(self):
        company = create_company_with_setup(name=unique_company_name())
        activate_core_modules(company)
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        user = User.objects.create_user(
            username="u1", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(user, roles["admin"], company, branch)
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.get(f"/api/modules/inactive-menus/?company={company.pk}")
        print("status", resp.status_code, str(resp.content)[:300])
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_my_menus_returns_200(self):
        company = create_company_with_setup(name=unique_company_name())
        activate_core_modules(company)
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        user = User.objects.create_user(
            username="u2", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(user, roles["admin"], company, branch)
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.get(f"/api/modules/my-menus/?company={company.pk}")
        print("my-menus status", resp.status_code, str(resp.content)[:300])
        self.assertEqual(resp.status_code, 200, resp.content)
