"""fixes16f — T1 قيد X-Branch:all، T2 التصفح الافتراضي."""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Branch, User
from core.tests_branch_scoping import make_company
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role
from retail.models import Product


class BranchAllPermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.sales = User.objects.create_user(
            username="sales1",
            password="pass12345",
            role=User.Role.SALES,
            company=cls.company,
            branch=cls.branch,
        )
        roles = {r.code: r for r in Role.objects.filter(company=cls.company)}
        assign_role(cls.sales, roles["sales"], cls.company, cls.branch)
        for branch, sku in ((cls.branch, "A1"), (cls.branch2, "A2")):
            Product.objects.create(
                company=cls.company,
                name=f"صنف {sku}",
                sku=sku,
                purchase_price=Decimal("50"),
                sale_price=Decimal("100"),
                tax_rate=Decimal("0"),
            )
        from retail.models import Stock

        products = list(Product.objects.filter(company=cls.company).order_by("sku"))
        Stock.objects.create(company=cls.company, branch=cls.branch, product=products[0], quantity=Decimal("10"))
        Stock.objects.create(company=cls.company, branch=cls.branch2, product=products[1], quantity=Decimal("5"))

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.sales.refresh_from_db()

    def _stock_branches(self, user, header):
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.get("/api/retail/stock/", HTTP_X_BRANCH=header, format="json")
        return resp

    def test_manager_all_shows_every_branch(self):
        resp = self._stock_branches(self.admin, "all")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({r["branch"] for r in resp.data["results"]}, {self.branch.pk, self.branch2.pk})

    def test_non_manager_all_stays_own_branch(self):
        resp = self._stock_branches(self.sales, "all")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({r["branch"] for r in resp.data["results"]}, {self.branch.pk})

    def test_branch_all_permission_grants_all(self):
        perm = Permission.objects.get(module__code="core", action="branch_all")
        sales_role = Role.objects.get(company=self.company, code="sales")
        RolePermission.objects.get_or_create(role=sales_role, permission=perm)
        resp = self._stock_branches(self.sales, "all")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({r["branch"] for r in resp.data["results"]}, {self.branch.pk, self.branch2.pk})

    def test_invalid_branch_value_400(self):
        for bad in ("abc", "999999", "-1"):
            resp = self._stock_branches(self.admin, bad)
            self.assertEqual(resp.status_code, 400, (bad, resp.content))

    def test_set_branch_all_non_manager_keeps_own(self):
        client = APIClient()
        client.force_authenticate(user=self.sales)
        resp = client.post("/api/core/users/set-branch/", {"branch": "all"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.sales.refresh_from_db()
        self.assertEqual(self.sales.branch_id, self.branch.pk)


class PaginationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        Product.objects.bulk_create(
            Product(
                company=cls.company,
                name=f"صنف {i}",
                sku=f"P{i:04d}",
                purchase_price=Decimal("10"),
                sale_price=Decimal("20"),
                tax_rate=Decimal("0"),
            )
            for i in range(105)
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_default_pagination_100(self):
        resp = self.client.get("/api/retail/products/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["count"], 105)
        self.assertEqual(len(resp.data["results"]), 100)
        self.assertIsNotNone(resp.data["next"])
        resp2 = self.client.get("/api/retail/products/?page=2", format="json")
        self.assertEqual(len(resp2.data["results"]), 5)
        self.assertIsNone(resp2.data["next"])

    def test_small_reference_list_unpaginated(self):
        resp = self.client.get("/api/core/branches/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIsInstance(resp.data, list)
        self.assertGreaterEqual(len(resp.data), 1)
