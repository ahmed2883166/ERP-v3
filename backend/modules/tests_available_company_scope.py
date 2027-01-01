"""قائمة الموديولات المتاحة محصورة في شركة المستخدم.

كان /api/modules/available/?company=<id> يقبل معرّف أي شركة من أي مستخدم
مسجّل، فيقرأ مستخدم شركةٍ تفعيلَ موديولات شركةٍ أخرى. القاعدة الآن: الشركة
من الجلسة دائمًا، و?company= للمشرف العام وحده.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_core_modules, activate_module
from permissions.services import assign_role, seed_default_roles


def make_company(name, username):
    company = create_company_with_setup(name=name)
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username=username,
        password="pass1234",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch=branch)
    return company, user


class AvailableModulesCompanyScopeTests(TestCase):
    def setUp(self):
        self.company_a, self.user_a = make_company("شركة أ", "user-a")
        self.company_b, self.user_b = make_company("شركة ب", "user-b")
        # موديول مفعّل في «ب» وحدها.
        activate_module(self.company_b, "retail")

    def _get(self, user, query=""):
        client = APIClient()
        client.force_authenticate(user)
        return client.get(f"/api/modules/available/{query}")

    def test_user_of_other_company_cannot_read_activation(self):
        own = self._get(self.user_a).data
        foreign = self._get(self.user_a, f"?company={self.company_b.pk}").data
        # نفس رد شركته بالحرف: معرّف شركة أخرى لا يغيّر شيئًا.
        self.assertEqual(own, foreign)

    def test_user_without_company_cannot_read_any_company(self):
        orphan = User.objects.create_user(username="orphan", password="pass1234", role=User.Role.ADMIN, company=None)
        resp = self._get(orphan, f"?company={self.company_b.pk}")
        self.assertEqual(resp.status_code, 200)
        codes_active = {m["code"] for m in resp.data if m.get("is_active")}
        self.assertNotIn("retail", codes_active)

    def test_superuser_can_read_requested_company(self):
        boss = User.objects.create_superuser(username="boss", password="pass1234", email="b@x.io")
        data = self._get(boss, f"?company={self.company_b.pk}").data
        active = {m["code"] for m in data if m.get("is_active")}
        self.assertIn("retail", active)
