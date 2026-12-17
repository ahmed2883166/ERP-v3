"""fixes29 wave6 — restaurant: أصناف القائمة سعر شركة-كامل (كتابة بكل الفروع)،
وقيم مالية سالبة مرفوضة."""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount

MENU_URL = "/api/restaurant/menu-items/"
ORDERS_URL = "/api/restaurant/orders/"


def _setup():
    company = create_company_with_setup(name="شركة المطعم ٢")
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "restaurant")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    admin = User.objects.create_user(
        username="rst_admin", password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(admin, roles["admin"], company, branch)
    TreasuryAccount.objects.create(
        company=company,
        name="خزينة المطعم",
        kind=TreasuryAccount.Kind.CASH,
        account=get_account(company, "1000"),
        branch=branch,
    )
    return company, branch, admin


def _branch_limited(company, branch, username):
    role = Role.objects.create(company=company, code=f"rst_{username}", name_ar=username)
    for permission in Permission.objects.filter(module__code="restaurant"):
        if permission.action == "branch_all":
            continue
        RolePermission.objects.create(role=role, permission=permission)
    user = User.objects.create_user(
        username=username, password="x", role=User.Role.ACCOUNTANT, company=company, branch=branch
    )
    assign_role(user, role, company, branch)
    return user


class MenuItemCompanyWideWriteTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = _setup()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.limited = _branch_limited(self.company, self.other_branch, "rst_limited")
        self.client = APIClient()

    def test_branch_limited_user_cannot_create_a_menu_item(self):
        self.client.force_authenticate(user=self.limited)
        resp = self.client.post(MENU_URL, {"name": "شاي", "price": "15"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_company_wide_admin_can_create_a_menu_item(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(MENU_URL, {"name": "شاي", "price": "15"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)


class NegativeMoneyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = _setup()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_negative_menu_price_is_rejected(self):
        resp = self.client.post(MENU_URL, {"name": "قهوة", "price": "-5"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("price", resp.json())

    def test_negative_order_total_is_rejected(self):
        resp = self.client.post(
            ORDERS_URL,
            {"table_number": "3", "status": "PENDING", "total_amount": "-100", "branch": self.branch.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("total_amount", resp.json())
