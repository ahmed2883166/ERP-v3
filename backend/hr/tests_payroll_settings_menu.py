"""«إعدادات المرتبات»: بند واحد في القائمة بدل خمسة (قرار أحمد ٢٨/١٢).

العيب على الكود:
- قوائم موديول الموارد البشرية (`hr/module_meta.py`) كانت تعرض خمسة بنود
  منفصلة لشاشات الإعداد: «تعريف البنود»، «تطبيق بند»، «قواعد المرتبات
  والضرائب»، «إعدادات التأمينات»، «إعدادات ضريبة المرتبات». أحمد طلب بندًا
  واحدًا «إعدادات المرتبات» جواه تابات للأقسام الخمسة.

الإصلاح:
- بند واحد `payroll-settings` بمسار `/hr/payroll-settings`، والخمسة القدام
  اتشالوا من القائمة (مساراتهم ورواتهم تفضل شغالة).
"""

from django.test import SimpleTestCase

from hr.module_meta import MODULE_META

OLD_PATHS = [
    "/hr/payroll-components",
    "/hr/payroll-components/assign",
    "/hr/rules",
    "/hr/insurance",
    "/hr/tax-settings",
]


class PayrollSettingsMenuTests(SimpleTestCase):
    def setUp(self):
        self.menus = MODULE_META["menus"]
        self.paths = [menu["path"] for menu in self.menus]

    def test_one_payroll_settings_item(self):
        item = next((m for m in self.menus if m["path"] == "/hr/payroll-settings"), None)
        self.assertIsNotNone(item, "بند «إعدادات المرتبات» مش موجود في القائمة")
        self.assertEqual(item["label_ar"], "إعدادات المرتبات")

    def test_old_settings_items_are_gone_from_the_menu(self):
        for path in OLD_PATHS:
            self.assertNotIn(path, self.paths, f"{path} لسه بندًا في القائمة")

    def test_menu_keys_are_unique(self):
        keys = [menu["key"] for menu in self.menus]
        self.assertEqual(len(keys), len(set(keys)))

    def test_menu_paths_are_unique(self):
        self.assertEqual(len(self.paths), len(set(self.paths)))
