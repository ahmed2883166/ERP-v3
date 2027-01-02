"""مسارات الموديولات غير المفعّلة — أساس تحويل الشاشة لصفحة «النشاط مش مفعّل».

الشركة بنشاط تجزئة كانت تفتح رابط شاشة الخدمات مباشرة فتُعرض شاشة فاضية
ويرد الـAPI بـ403 «الوحدة غير مفعّلة». القائمة لا ترسل شاشات غير المفعّل،
فالواجهة تحتاج معرفة أن المسار يخص موديولًا غير مفعّل لتحوّل الزائر.
"""

from django.test import TestCase

from modules.services import get_inactive_menu_paths
from purchasing.tests import make_company


class InactiveMenuPathsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def test_inactive_module_paths_are_returned(self):
        paths = {row["path"] for row in get_inactive_menu_paths(self.company)}
        # موديول الخدمات غير مفعّل في شركة الاختبار (تجزئة/مشتريات).
        self.assertIn("/services/contracts", paths)

    def test_active_module_paths_are_not_listed(self):
        from modules.services import activate_module

        activate_module(self.company, "services")
        paths = {row["path"] for row in get_inactive_menu_paths(self.company)}
        self.assertNotIn("/services/contracts", paths)

    def test_company_without_company_returns_empty(self):
        self.assertEqual(get_inactive_menu_paths(None), [])
