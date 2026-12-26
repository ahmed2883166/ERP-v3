"""مستندات العملاء والموردين: مسار صلاحية إضافي لشركة بلا تجارة/مشتريات.

بلاغ المالك (٢٦/١٢): الدفعات المقدمة من العملاء وإيصالات العملاء ومدفوعات
وسلف الموردين كانت حبيسة موديولي التجزئة والمشتريات، فشركة بلا هذين
الموديولين لا تستطيع تسجيلها — وهي مستندات ذمم تخص كل شركة.

الإصلاح **إضافة لا استبدال**: كل مستند يُقبل من موديوله الأصلي أو من
`partners` (بديل)، والقوائم تعرضه لكل شركة. ولا يُسحب من أي دور شيء:
من يملك `retail:post` يعمل كما كان، ومن يملك `partners:post` يعمل أيضًا.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from modules.models import CompanyModule
from modules.services import get_company_menus
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, invalidate_module_cache
from retail.tests import make_company

RECEIPTS_URL = "/api/retail/customer-receipts/"
ADVANCES_URL = "/api/retail/customer-advances/"
SUPPLIER_PAYMENTS_URL = "/api/purchasing/payments/"
SUPPLIER_ADVANCES_URL = "/api/purchasing/supplier-advances/"

CORE_DOCUMENT_PATHS = {
    "/retail/receipts",
    "/retail/customer-advances",
    "/purchasing/payments",
    "/purchasing/supplier-advances",
}


def _make_user(company, branch, code, permissions):
    """مستخدم بدور مخصّص يحمل (موديول، إجراء) المذكورة فقط."""
    role = Role.objects.create(company=company, code=code, name_ar=code)
    for module_code, action in permissions:
        RolePermission.objects.create(
            role=role,
            permission=Permission.objects.get(module__code=module_code, action=action),
        )
    user = User.objects.create_user(
        username=code,
        password="pass12345",
        role=User.Role.ACCOUNTANT,
        company=company,
        branch=branch,
    )
    assign_role(user, role, company, branch)
    return user


class CoreDocumentsWithoutActivityModuleTests(TestCase):
    """شركة بلا تجارة/مشتريات: المستندات تعمل من موديول الشراكات."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()

    def setUp(self):
        CompanyModule.objects.filter(company=self.company, module__code__in=["retail", "purchasing"]).update(
            is_active=False
        )
        invalidate_module_cache()

    def _client(self, permissions):
        user = _make_user(self.company, self.branch, f"u{len(permissions)}-{Permission.objects.count()}", permissions)
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_receipts_list_reads_with_partners_view_only(self):
        client = self._client([("partners", "view")])
        resp = client.get(RECEIPTS_URL, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_customer_advances_list_reads_with_partners_view_only(self):
        client = self._client([("partners", "view")])
        resp = client.get(ADVANCES_URL, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_supplier_payments_and_advances_read_with_partners_view(self):
        client = self._client([("partners", "view")])
        for url in (SUPPLIER_PAYMENTS_URL, SUPPLIER_ADVANCES_URL):
            self.assertEqual(client.get(url, format="json").status_code, 200, url)

    def test_receipt_create_passes_permission_with_partners_create(self):
        """لا 403: الطلب يمرّ لمرحلة التحقق (400 لنقص البيانات) بصلاحية partners."""
        client = self._client([("partners", "view"), ("partners", "create")])
        resp = client.post(RECEIPTS_URL, {}, format="json")
        self.assertNotEqual(resp.status_code, 403, resp.content)
        self.assertNotEqual(resp.status_code, 401, resp.content)

    def test_user_without_any_of_the_two_gets_403(self):
        client = self._client([("partners", "view")])  # view بلا create
        resp = client.post(RECEIPTS_URL, {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_menus_show_the_four_documents_for_a_company_without_retail(self):
        paths = {menu["path"] for menu in get_company_menus(self.company)}
        self.assertTrue(CORE_DOCUMENT_PATHS.issubset(paths), CORE_DOCUMENT_PATHS - paths)

    def test_menus_keep_showing_for_retail_only_user(self):
        """من كان يرى البند بـretail:view وحده يظل يراه (بديل لا استبدال)."""
        user = _make_user(self.company, self.branch, "retail-view-only", [("retail", "view")])
        paths = {menu["path"] for menu in get_company_menus(self.company, user=user)}
        self.assertIn("/retail/receipts", paths)


class OriginalActivityModulesStillWorkTests(TestCase):
    """الشركة اللي عندها تجارة/مشتريات: نفس الصلاحيات القديمة تعمل كما هي."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()

    def test_retail_post_alone_still_posts_customer_advance(self):
        user = _make_user(self.company, self.branch, "retail-post-only", [("retail", "view"), ("retail", "create")])
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.post(ADVANCES_URL, {}, format="json")
        self.assertNotEqual(resp.status_code, 403, resp.content)

    def test_purchasing_post_alone_still_posts_supplier_payment(self):
        user = _make_user(
            self.company, self.branch, "purchasing-post-only", [("purchasing", "view"), ("purchasing", "post")]
        )
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.post(SUPPLIER_PAYMENTS_URL, {}, format="json")
        self.assertNotEqual(resp.status_code, 403, resp.content)
