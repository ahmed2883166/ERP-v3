"""ب33 (بند ٥١): دور افتراضي لموظف التجارة الخارجية.

قبل هذا البند كانت الأدوار المبذورة: مدير، محاسب، محاسب أول، مدير مالي،
موارد بشرية، مبيعات، كاشير، أمين مخزن، موظف طبي، مشاهدة — ولا دور لمن
يعمل على الشحنات والاعتمادات. من يحتاجه كان يُمنح «محاسب» (أوسع من
عمله: ترحيل قيود وعكس وذمة) أو تُربط له صلاحياته يدويًا صلاحية صلاحية.
"""

from core.services import create_company_with_setup
from permissions.models import Role, RolePermission
from permissions.services import seed_default_roles


class ForeignTradeStaffRoleTests(__import__("django.test").test.TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة دور التجارة الخارجية")
        self.roles = seed_default_roles(self.company)

    def _codes(self, role):
        return {row.permission.code for row in role.role_permissions.select_related("permission__module")}

    def test_role_is_seeded_with_its_activity_permissions(self):
        role = Role.objects.get(company=self.company, code="foreigntrade_staff")
        self.assertTrue(role.is_default)
        codes = self._codes(role)
        # العمل اليومي على الشحنة والاعتماد: عرض وإنشاء وتعديل وترحيل.
        for code in ("foreigntrade:view", "foreigntrade:create", "foreigntrade:edit", "foreigntrade:post"):
            self.assertIn(code, codes)
        # ولا يفتح ما ليس من عمله: عكس، حذف، اعتماد، ولا أفعال الذمة المالية.
        for code in ("foreigntrade:reverse", "foreigntrade:delete", "foreigntrade:approve"):
            self.assertNotIn(code, codes)

    def test_role_does_not_grant_payroll_or_audit(self):
        role = Role.objects.get(company=self.company, code="foreigntrade_staff")
        codes = self._codes(role)
        self.assertNotIn("hr:view_payroll", codes)
        self.assertNotIn("audit:view", codes)

    def test_seeding_twice_does_not_duplicate_the_role(self):
        seed_default_roles(self.company)
        self.assertEqual(
            Role.objects.filter(company=self.company, code="foreigntrade_staff").count(),
            1,
        )
        self.assertTrue(RolePermission.objects.filter(role__code="foreigntrade_staff").exists())
