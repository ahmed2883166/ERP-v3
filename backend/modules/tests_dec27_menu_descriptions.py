"""وصف القائمة: سطر صغير تحت اسم البند يوضّح وظيفته.

أحمد (٢٧ ديسمبر ٢٠٢٦): «يبقوا تحت بعض وتوضح دى ايه ودى ايه بدل ما هما نفس
الاسم». كان في مجموعة «التأمينات والضرائب» **بندان بنفس الاسم بالحرف**
(«التأمينات الاجتماعية» للإعدادات والتقرير)، و«ضريبة المرتبات» جنب «ضريبة
كسب العمل» — فالشاشات المتشابهة صارت متمايزة بالاسم والوصف معًا.

الحقل اختياري: البنود التي لا وصف لها تُرسل `""` وتظهر كما كانت.
"""

from django.test import TestCase

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules, get_company_menus
from permissions.services import assign_role, seed_default_roles


def make_company(country="EG", username="menus_admin"):
    company = create_company_with_setup(
        name=unique_company_name(), country=country, currency_code="EGP" if country == "EG" else "SAR"
    )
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
    assign_role(user, roles["admin"], company, branch)
    return company, user


class MenuDescriptionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, _user = make_company("EG", username="menus_admin")

    def _menus(self):
        return {menu["path"]: menu for menu in get_company_menus(self.company)}

    def test_tax_and_insurance_screens_have_distinct_labels_and_descriptions(self):
        menus = self._menus()
        expected = {
            # ٢٨/١٢: إعدادات التأمينات وشرائح الضريبة بقت تابات داخل بند واحد
            # «إعدادات المرتبات» — والفحص على وصف البند الواحد وتمييزه.
            "/hr/payroll-settings": (
                "إعدادات المرتبات",
                "البنود وتطبيقها، والتأمينات، وشرائح الضريبة، وقواعد الحساب والحوافز",
            ),
            "/hr/insurance-settlements": ("سداد التأمينات للمصلحة", "دفع المستحق عن فترة"),
            "/reports/social-insurance": ("تقرير التأمينات", "حركة استقطاعات التأمينات وسدادها"),
            "/reports/payroll-tax": ("تقرير ضريبة كسب العمل", "حركة الضريبة المستحقة والمسددة"),
        }
        for path, (label, description) in expected.items():
            self.assertIn(path, menus, path)
            self.assertEqual(menus[path]["label_ar"], label, path)
            self.assertEqual(menus[path]["description_ar"], description, path)

    def test_no_two_screens_share_the_same_label(self):
        """الاسمان المكرران كانا أصل اللبس: «التأمينات الاجتماعية» مرتين."""
        labels = [menu["label_ar"] for menu in get_company_menus(self.company)]
        duplicates = {label for label in labels if labels.count(label) > 1}
        self.assertEqual(duplicates, set())

    def test_menus_without_a_description_stay_empty_not_missing(self):
        menus = get_company_menus(self.company)
        # الحقل موجود في كل بند (شكل استجابة ثابت) وفارغ حيث لا وصف.
        for menu in menus:
            self.assertIn("description_ar", menu)
        plain = [menu for menu in menus if menu["path"] == "/hr/employees"]
        self.assertEqual(plain[0]["description_ar"], "")
