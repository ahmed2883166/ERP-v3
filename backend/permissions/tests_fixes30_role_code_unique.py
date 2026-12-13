"""fixes30 — كود دور مكرر داخل الشركة: 400 برسالة واضحة لا 500.

`Role.code` فريد داخل الشركة (unique_together)، والمسلسل لم يكن يفحصه،
فالتكرار يصل إلى قاعدة البيانات ويُرمى IntegrityError → 500. الفحص هنا
يغطي الإنشاء وتعديل دور إلى كود قائم، ولا يمنع إعادة إرسال كود الدور
نفسه عند تعديله.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from permissions.models import Role
from purchasing.tests import make_company

ROLES_URL = "/api/permissions/roles/"


class RoleCodeUniquenessTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _payload(self, code, name="دور جديد"):
        return {"code": code, "name_ar": name, "permission_codes": ["core:view"]}

    def test_duplicate_code_on_create_is_400(self):
        before = Role.objects.filter(company=self.company).count()
        resp = self.client.post(ROLES_URL, self._payload("accountant"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مستخدم بالفعل", str(resp.json().get("code")))
        self.assertEqual(Role.objects.filter(company=self.company).count(), before)

    def test_duplicate_code_on_update_is_400(self):
        role = Role.objects.create(company=self.company, code="custom_role", name_ar="دور مخصص")
        resp = self.client.patch(f"{ROLES_URL}{role.pk}/", {"code": "accountant"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        role.refresh_from_db()
        self.assertEqual(role.code, "custom_role")

    def test_new_code_and_same_code_on_update_pass(self):
        created = self.client.post(ROLES_URL, self._payload("custom_fresh"), format="json")
        self.assertEqual(created.status_code, 201, created.content)
        # إعادة إرسال الكود نفسه مع تعديل الاسم ليست تكرارًا.
        updated = self.client.patch(
            f"{ROLES_URL}{created.data['id']}/", {"code": "custom_fresh", "name_ar": "اسم جديد"}, format="json"
        )
        self.assertEqual(updated.status_code, 200, updated.content)

    def test_same_code_in_another_company_is_allowed(self):
        """التفرّد داخل الشركة وحدها: كود مستخدم في شركة أخرى لا يمنع هنا."""
        from core.services import create_company_with_setup

        other = create_company_with_setup(name="شركة ثانية")
        Role.objects.create(company=other, code="cross_company", name_ar="دور الشركة الثانية")
        resp = self.client.post(ROLES_URL, self._payload("cross_company"), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
