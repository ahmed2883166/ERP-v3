"""إنشاء طلب مطعم لمستخدم «كل الفروع» بلا فرع (بند ٣ من مراجعة ١٧ ديسمبر).

الموديول بلا شاشة بعد، فلا حقل فرع يختاره المستخدم. صاحب «كل الفروع»
بلا فرع على حسابه كان يُرد ٤٠٠ «اختر الفرع» على حقل غير موجود في أي
شاشة، فيقف إنشاء الطلبات عنده. القرار: يُنسب الطلب لفرع الشركة
الرئيسي (فرع الإعداد) ويُقبض في خزينته — ولو أرسل فرعًا صريحًا أو كان
محدودًا بفرع فسلوكه كما هو.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Branch, User
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role
from restaurant.models import MenuItem, RestaurantOrder
from restaurant.tests import make_company
from treasury.models import TreasuryAccount

ORDERS_URL = "/api/restaurant/orders/"


def company_wide_user(company):
    """مستخدم بكل صلاحيات الشركة والفروع وبلا فرع على حسابه."""
    role = Role.objects.create(company=company, code="cw_manager", name_ar="مدير كل الفروع")
    for permission in Permission.objects.filter(module__code__in=("core", "restaurant", "treasury")):
        RolePermission.objects.create(role=role, permission=permission)
    user = User.objects.create_user(
        username="cw-manager",
        password="pass1234",
        role=User.Role.ADMIN,
        company=company,
        branch=None,
    )
    assign_role(user, role, company, None)
    return user


class RestaurantBranchlessCreateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.manager = company_wide_user(self.company)
        self.client = APIClient()
        self.client.force_authenticate(user=self.manager)
        self.cola = MenuItem.objects.create(company=self.company, name="كولا", price=Decimal("100"))
        self.treasury = TreasuryAccount.objects.get(company=self.company, branch=self.branch)

    def _create(self, payload):
        return self.client.post(ORDERS_URL, payload, format="json")

    def test_company_wide_user_creates_order_on_the_main_branch(self):
        resp = self._create(
            {
                "table_number": "T1",
                "lines": [{"menu_item": self.cola.pk, "quantity": "1", "unit_price": "100", "tax_rate": "14"}],
            }
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order = RestaurantOrder.objects.get(pk=resp.data["id"])
        self.assertEqual(order.branch_id, self.branch.pk)
        self.assertEqual(resp.data["branch"], self.branch.pk)

    def test_order_paid_by_company_wide_user_receipts_the_main_branch(self):
        resp = self._create(
            {
                "table_number": "T2",
                "lines": [{"menu_item": self.cola.pk, "quantity": "1", "unit_price": "100", "tax_rate": "14"}],
            }
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        paid = self.client.patch(f"{ORDERS_URL}{resp.data['id']}/", {"status": "PAID"}, format="json")
        self.assertEqual(paid.status_code, 200, paid.content)
        order = RestaurantOrder.objects.get(pk=resp.data["id"])
        self.assertIsNotNone(order.treasury_transaction_id)
        self.assertEqual(order.treasury_transaction.treasury_account_id, self.treasury.pk)

    def test_explicit_branch_still_wins(self):
        other = Branch.objects.create(company=self.company, name="فرع تاني", is_main=False)
        resp = self._create(
            {
                "table_number": "T3",
                "branch": other.pk,
                "lines": [{"menu_item": self.cola.pk, "quantity": "1", "unit_price": "100", "tax_rate": "14"}],
            }
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order = RestaurantOrder.objects.get(pk=resp.data["id"])
        self.assertEqual(order.branch_id, other.pk)

    def test_branch_limited_user_still_creates_in_own_branch(self):
        self.client.force_authenticate(user=self.admin)
        resp = self._create(
            {
                "table_number": "T4",
                "lines": [{"menu_item": self.cola.pk, "quantity": "1", "unit_price": "100", "tax_rate": "14"}],
            }
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order = RestaurantOrder.objects.get(pk=resp.data["id"])
        self.assertEqual(order.branch_id, self.branch.pk)
