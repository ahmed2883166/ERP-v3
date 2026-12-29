"""صلاحيات: طريقة غير مسموحة في الـViewSet ترد 405 لا 403.

بند منخفض في مراجعة ٢٦ ديسمبر: مدير شركة «أ» يحذف عميلًا في شركة «ب» فيرد
403، بينما القراءة والتعديل يردان 404 — العزل صامد (لا حذف يحدث) لكن 403
على طريقة غير مدعومة أصلًا تكشف أن الرقم موجود، وتوحي بأن المسار مسألة
صلاحية. حذف العميل غير مسموح في `CustomerViewSet` أصلًا (`http_method_names`
بلا delete)، فالصواب 405: نفس الرد لموجود وغير موجود، بلا كشف.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from partners.models import Customer
from permissions.services import assign_role, seed_default_roles


class MethodNotAllowedNotPermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company_a = create_company_with_setup(name="شركة أ")
        cls.company_b = create_company_with_setup(name="شركة ب")
        roles_a = seed_default_roles(cls.company_a)
        branch_a = cls.company_a.branches.filter(is_main=True).first()
        cls.admin_a = User.objects.create_user(
            username="admin-a", password="pass1234", role=User.Role.ADMIN, company=cls.company_a, branch=branch_a
        )
        assign_role(cls.admin_a, roles_a["admin"], cls.company_a, branch_a)
        cls.customer_b = Customer.objects.create(company=cls.company_b, name="عميل ب")

    def _client(self):
        client = APIClient()
        client.force_authenticate(user=self.admin_a)
        return client

    def test_delete_foreign_customer_is_method_not_allowed(self):
        resp = self._client().delete(f"/api/partners/customers/{self.customer_b.pk}/")
        self.assertEqual(resp.status_code, 405, resp.content)
        self.assertTrue(Customer.objects.filter(pk=self.customer_b.pk).exists())

    def test_delete_absent_customer_answers_the_same(self):
        # نفس الرد لرقم غير موجود: لا كشف لوجود الرقم.
        resp = self._client().delete("/api/partners/customers/999999/")
        self.assertEqual(resp.status_code, 405, resp.content)
