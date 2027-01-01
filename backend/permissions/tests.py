"""اختبارات الصلاحيات: 403 بدون صلاحية، /me/، وبذرة الأدوار."""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from permissions.models import Permission, Role
from permissions.services import assign_role, seed_default_roles


def make_company():
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    return company, branch, roles


def make_user(username, role_code, company, branch, roles):
    user = User.objects.create_user(
        username=username,
        password="pass1234",
        role=role_code,
        company=company,
        branch=branch,
    )
    assign_role(user, roles[role_code], company, branch)
    return user


class PermissionTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.roles = make_company()
        self.admin = make_user("admin", "admin", self.company, self.branch, self.roles)
        self.accountant = make_user("acc", "accountant", self.company, self.branch, self.roles)
        self.sales = make_user("sales", "sales", self.company, self.branch, self.roles)
        self.viewer = make_user("viewer", "viewer", self.company, self.branch, self.roles)

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_default_roles_seeded(self):
        # ١١ دورًا افتراضيًا: الستة القديمة + قوالب ٢٣/١٢ (محاسب أول، كاشير،
        # أمين مخزن، موظف طبي) + موظف تجارة خارجية (ب33).
        self.assertEqual(Role.objects.filter(company=self.company).count(), 11)
        self.assertTrue(Role.objects.filter(company=self.company, code="hr").exists())
        self.assertTrue(Role.objects.filter(company=self.company, code="foreigntrade_staff").exists())
        # بذرة الصلاحيات: كل (موديول × إجراء) موجود
        self.assertTrue(Permission.objects.filter(module__code="retail", action="post").exists())
        self.assertTrue(Permission.objects.filter(module__code="permissions", action="manage").exists())
        self.assertTrue(Permission.objects.filter(module__code="hr", action="post").exists())
        # دور المدير يملك كل شيء
        admin_perms = self.roles["admin"].role_permissions.count()
        self.assertEqual(admin_perms, Permission.objects.count())

    def test_viewer_cannot_create_product(self):
        client = self._client(self.viewer)
        resp = client.post(
            "/api/retail/products/",
            {
                "name": "صنف",
                "sku": "X1",
                "sale_price": "10",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403)

    def test_viewer_can_read_products(self):
        client = self._client(self.viewer)
        resp = client.get("/api/retail/products/")
        self.assertEqual(resp.status_code, 200)

    def test_sales_cannot_reverse_invoice(self):
        # رقم غير موجود: الرد 404 قبل فحص الصلاحية (م١٠ — لا كشف لوجود رقم
        # لمستند خارج نطاق المستخدم). ونقص الصلاحية نفسه مُثبَت أدناه.
        client = self._client(self.sales)
        resp = client.post("/api/retail/invoices/999999/reverse/", {"reason": "سبب اختباري للعكس"}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        codes = {rp.permission.code for rp in self.roles["sales"].role_permissions.select_related("permission__module")}
        self.assertNotIn("retail:reverse", codes)

    def test_sales_cannot_delete_product(self):
        # مستند موجود في شركته: الرفض 403 الحقيقي (لا 404)، والصنف يبقى.
        from retail.models import Product

        product = Product.objects.create(company=self.company, name="صنف اختبار", sku="SKU-DEL", image="")
        client = self._client(self.sales)
        resp = client.delete(f"/api/retail/products/{product.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(Product.objects.filter(pk=product.pk).exists())

    def test_accountant_cannot_manage_modules(self):
        client = self._client(self.accountant)
        resp = client.post("/api/modules/activate/", {"code": "medical"}, format="json")
        self.assertEqual(resp.status_code, 403)

    def test_admin_can_create_product(self):
        client = self._client(self.admin)
        resp = client.post(
            "/api/retail/products/",
            {
                "name": "صنف",
                "sku": "X1",
                "sale_price": "10",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_me_endpoint(self):
        client = self._client(self.viewer)
        resp = client.get("/api/permissions/me/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("retail:view", resp.data["permissions"])
        self.assertNotIn("retail:create", resp.data["permissions"])
        self.assertEqual(resp.data["roles"], ["viewer"])

        client = self._client(self.sales)
        resp = client.get("/api/permissions/me/")
        self.assertIn("retail:create", resp.data["permissions"])
        self.assertIn("retail:post", resp.data["permissions"])
        self.assertNotIn("retail:reverse", resp.data["permissions"])
        self.assertNotIn("retail:delete", resp.data["permissions"])

    def test_custom_role(self):
        role = Role.objects.create(
            company=self.company,
            code="warehouse_clerk",
            name_ar="أمين مخزن",
        )
        perm = Permission.objects.get(module__code="retail", action="view")
        role.role_permissions.create(permission=perm)
        user = User.objects.create_user(
            username="keeper",
            password="pass1234",
            role="viewer",
            company=self.company,
            branch=self.branch,
        )
        assign_role(user, role, self.company, self.branch)
        client = self._client(user)
        self.assertEqual(client.get("/api/retail/products/").status_code, 200)
        self.assertEqual(client.get("/api/retail/invoices/").status_code, 200)
        self.assertEqual(
            client.post(
                "/api/retail/products/",
                {
                    "name": "x",
                    "sku": "y",
                },
                format="json",
            ).status_code,
            403,
        )
