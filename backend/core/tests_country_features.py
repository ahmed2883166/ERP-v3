"""بنود النظام المرتبطة بالبلد: جدول واحد، قوائم مفلترة، ورفض على السيرفر.

البنود التي تخص بلدًا (ضريبة الزكاة للسعودية والخليج، إقرار القيمة المضافة
وخصم المنبع لمصر) تُعرَّف في `core/country_features` وحدها. هنا نحمي هذا
الجدول: كل بند قائمة يشير إلى بند معروف، والبلاد معروفة، والقوائم تُصفَّى
ببلد الشركة، والموديول المخصص لبلد آخر لا يُفعّل.
"""

import copy
from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.country_features import (
    COUNTRY_NAMES,
    FEATURES,
    CountryFeatureError,
    assert_feature_available,
    assert_module_supports_country,
    is_feature_available,
    visible_menus,
)
from core.models import Company, User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.registry import REGISTRY, REGISTRY_BY_CODE
from modules.services import activate_core_modules, activate_module, get_company_menus
from permissions.services import assign_role, seed_default_roles


def make_company(country="EG", username="admin"):
    currency = "SAR" if country == "SA" else "EGP"
    company = create_company_with_setup(name=unique_company_name(), country=country, currency_code=currency)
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


class CountryFeatureRegistryTests(TestCase):
    """سلامة الجدول نفسه — أي خطأ إملائي هنا يُخفي بندًا بصمت."""

    def test_every_menu_feature_is_known(self):
        for meta in REGISTRY:
            for menu in meta.get("menus") or []:
                feature_code = menu.get("feature")
                if feature_code:
                    self.assertIn(
                        feature_code,
                        FEATURES,
                        f"بند القائمة «{menu.get('key')}» في موديول {meta['code']} يشير إلى بند غير معروف.",
                    )

    def test_every_feature_country_is_known(self):
        for code, meta in FEATURES.items():
            self.assertTrue(meta["countries"], f"البند {code} بلا بلاد — بند عام لا يُدرج هنا.")
            for country in meta["countries"]:
                self.assertIn(country, COUNTRY_NAMES, f"البند {code} يحمل بلدًا غير معروف: {country}")

    def test_country_names_match_company_choices(self):
        # اسم البلد في الجدول هو نفسه اسمه في نموذج الشركة — لا مصدرين.
        labels = dict(Company.Country.choices)
        for code, label in labels.items():
            self.assertEqual(COUNTRY_NAMES[code], label)

    def test_module_countries_are_known(self):
        for meta in REGISTRY:
            for country in meta.get("countries") or []:
                self.assertIn(country, COUNTRY_NAMES)


class CountryFeatureRuleTests(TestCase):
    """قاعدة البند نفسها: زكاة للسعودية والخليج، ضرائب مصر لمصر."""

    def test_zakat_is_gulf_only(self):
        self.assertTrue(is_feature_available("SA", "zakat"))
        for gulf in ("AE", "KW", "QA", "BH", "OM"):
            self.assertTrue(is_feature_available(gulf, "zakat"))
        self.assertFalse(is_feature_available("EG", "zakat"))

    def test_egyptian_tax_items_are_egypt_only(self):
        for feature_code in ("vat_return", "withholding", "eg_standard_tax_codes", "eta_einvoice"):
            self.assertTrue(is_feature_available("EG", feature_code))
            self.assertFalse(is_feature_available("SA", feature_code))

    def test_zatca_is_saudi_only(self):
        self.assertTrue(is_feature_available("SA", "zatca_einvoice"))
        self.assertFalse(is_feature_available("EG", "zatca_einvoice"))

    def test_unknown_feature_is_not_available(self):
        self.assertFalse(is_feature_available("EG", "not-a-feature"))

    def test_refusal_message_names_country(self):
        with self.assertRaises(CountryFeatureError) as ctx:
            assert_feature_available("EG", "zakat")
        message = str(ctx.exception)
        self.assertIn("الزكاة", message)
        self.assertIn("مصر", message)

    def test_menus_filtered_by_country(self):
        menus = [
            {"key": "zakat", "feature": "zakat"},
            {"key": "vat", "feature": "vat_return"},
            {"key": "tax-codes"},
        ]
        self.assertEqual([m["key"] for m in visible_menus("EG", menus)], ["vat", "tax-codes"])
        self.assertEqual([m["key"] for m in visible_menus("SA", menus)], ["zakat", "tax-codes"])

    def test_module_country_gate(self):
        saudi_module = {"code": "x", "name_ar": "موديول سعودي", "countries": ["SA"]}
        assert_module_supports_country("SA", saudi_module)
        with self.assertRaises(CountryFeatureError):
            assert_module_supports_country("EG", saudi_module)
        # بلا countries = موديول عام لكل البلاد.
        assert_module_supports_country("EG", {"code": "y"})


class CompanyMenusByCountryTests(TestCase):
    """القوائم التي تصل للواجهة فعلًا (الواجهة تبنيها من /api/modules/my-menus/)."""

    @classmethod
    def setUpTestData(cls):
        cls.eg_company, cls.eg_user = make_company("EG", username="eg_admin")
        cls.sa_company, cls.sa_user = make_company("SA", username="sa_admin")

    def _paths(self, company):
        return {m["path"] for m in get_company_menus(company)}

    def test_egypt_company_has_no_zakat(self):
        paths = self._paths(self.eg_company)
        self.assertNotIn("/integrations/zakat", paths)
        self.assertIn("/tax/vat-return", paths)
        self.assertIn("/tax/withholding", paths)

    def test_saudi_company_has_zakat_and_no_egyptian_tax_screens(self):
        paths = self._paths(self.sa_company)
        self.assertIn("/integrations/zakat", paths)
        self.assertNotIn("/tax/vat-return", paths)
        self.assertNotIn("/tax/withholding", paths)
        # شاشة الأكواد الضريبية عامة (كل بلد يُدخل أكواده) فتبقى.
        self.assertIn("/tax/tax-codes", paths)

    def test_my_menus_api_filters_by_company_country(self):
        eg_client = APIClient()
        eg_client.force_authenticate(user=self.eg_user)
        resp = eg_client.get("/api/modules/my-menus/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertNotIn("/integrations/zakat", {m["path"] for m in resp.data})

        sa_client = APIClient()
        sa_client.force_authenticate(user=self.sa_user)
        resp = sa_client.get("/api/modules/my-menus/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("/integrations/zakat", {m["path"] for m in resp.data})

    def test_available_modules_payload_hides_foreign_menus(self):
        # شاشة إدارة الموديولات تعرض بنود كل موديول: بند بلد آخر لا يظهر فيها.
        client = APIClient()
        client.force_authenticate(user=self.eg_user)
        resp = client.get("/api/modules/available/")
        self.assertEqual(resp.status_code, 200, resp.content)
        integrations = next(m for m in resp.data if m["code"] == "integrations")
        self.assertNotIn("/integrations/zakat", {menu["path"] for menu in integrations["menus"]})

        client = APIClient()
        client.force_authenticate(user=self.sa_user)
        resp = client.get("/api/modules/available/")
        integrations = next(m for m in resp.data if m["code"] == "integrations")
        self.assertIn("/integrations/zakat", {menu["path"] for menu in integrations["menus"]})

    def test_country_scoped_module_cannot_be_activated_for_other_country(self):
        """السيرفر يرفض تفعيل موديول يخص بلدًا آخر — لا إخفاء واجهة فقط."""
        meta = copy.deepcopy(REGISTRY_BY_CODE["restaurant"])
        meta["countries"] = ["SA"]
        with mock.patch.dict(REGISTRY_BY_CODE, {"restaurant": meta}):
            with self.assertRaises(ValueError) as ctx:
                activate_module(self.eg_company, "restaurant")
            self.assertIn("مصر", str(ctx.exception))
            # الشركة السعودية تفعّله عاديًا.
            activate_module(self.sa_company, "restaurant")
