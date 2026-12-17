"""مراجعة 16 ديسمبر — البند ٩١: صلاحيات مزروعة ميتة أو مضللة.

الحارس: أي موديول واجهته بلا DELETE لا تُزرع له `delete`، و`modules:view`
و`integrations:view` باقيتان لأن بوابة الواجهة تفحصهما.
"""

from django.test import SimpleTestCase

from permissions.services import PER_MODULE_ACTIONS

# واجهات بلا حذف مباشر: الإلغاء بالعكس لا بالحذف.
NO_DELETE_APPS = ("custody", "accruals", "cheques", "petty_cash", "cash_commitments", "printing", "alerts", "budgets")


class DeadPermissionSeedTests(SimpleTestCase):
    def test_apps_without_delete_endpoint_seed_no_delete_permission(self):
        for app in NO_DELETE_APPS:
            actions = PER_MODULE_ACTIONS.get(app, [])
            self.assertNotIn("delete", actions, f"{app}:delete مزروعة بلا مسار حذف على الخادم")

    def test_nav_gate_permissions_are_seeded(self):
        # بنود القائمة تُفحص بـ`${module}:view` في الواجهة — حذفها يقفل الشاشة.
        self.assertIn("view", PER_MODULE_ACTIONS.get("modules", []))
        self.assertIn("view", PER_MODULE_ACTIONS.get("integrations", []))

    def test_integrations_manage_is_not_seeded(self):
        # لا مسار خادم ولا واجهة يفحص integrations:manage.
        self.assertNotIn("manage", PER_MODULE_ACTIONS.get("integrations", []))
