"""بوابة البلد على واجهات الضرائب: إقرار القيمة المضافة وخصم المنبع لمصر وحدها.

شركة سعودية لا ترى الشاشتين في القوائم (اختبارات
core/tests_country_features) ولا يقبل السيرفر أي طلب عليهما — وهذا ما
نثبته هنا. الأكواد الضريبية شاشة عامة فتبقى مفتوحة للبلدين.
"""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles

VAT_URL = "/api/tax/vat-returns/"
WHT_RATES_URL = "/api/tax/wht-rates/"
WHT_REPORT_URL = "/api/tax/wht-report/"
TAX_CODES_URL = "/api/tax/tax-codes/"


def make_company(country):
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
        username="admin",
        password="pass1234",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


def last_full_month():
    today = datetime.date.today()
    first = today.replace(day=1)
    end = first - datetime.timedelta(days=1)
    return end.replace(day=1), end


class EgyptTaxScreensTests(TestCase):
    """شركة مصر: الإقرار وخصم المنبع يعملان."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company("EG")
        cls.month_start, cls.month_end = last_full_month()
        create_fiscal_year(cls.company, cls.month_start.year)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_vat_return_can_be_created(self):
        resp = self.client.post(
            VAT_URL,
            {"period_start": str(self.month_start), "period_end": str(self.month_end)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_wht_rates_are_available(self):
        resp = self.client.get(WHT_RATES_URL)
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_wht_report_is_available(self):
        resp = self.client.get(WHT_REPORT_URL, {"date_from": str(self.month_start), "date_to": str(self.month_end)})
        self.assertEqual(resp.status_code, 200, resp.content)


class SaudiTaxScreensTests(TestCase):
    """شركة سعودية: الإقرار وخصم المنبع مرفوضان على السيرفر (بندان مصريان)."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company("SA")
        cls.month_start, cls.month_end = last_full_month()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_vat_return_list_is_empty_not_an_error(self):
        # القوائم لا تفشل بسبب بلد الشركة: 200 بقائمة فاضية.
        resp = self.client.get(VAT_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        self.assertEqual(list(rows), [])

    def test_vat_return_create_is_rejected(self):
        resp = self.client.post(
            VAT_URL,
            {"period_start": str(self.month_start), "period_end": str(self.month_end)},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_vat_preview_is_forbidden(self):
        resp = self.client.get(
            f"{VAT_URL}preview/", {"period_start": str(self.month_start), "period_end": str(self.month_end)}
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("القيمة المضافة", str(resp.data["detail"]))

    def test_wht_rates_list_is_empty_not_an_error(self):
        resp = self.client.get(WHT_RATES_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(list(resp.data), [])

    def test_creating_a_wht_rate_is_rejected(self):
        resp = self.client.post(WHT_RATES_URL, {"name": "توريدات", "rate": "1"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("خصم المنبع", str(resp.data["detail"]))

    def test_wht_report_is_forbidden(self):
        resp = self.client.get(WHT_REPORT_URL, {"date_from": str(self.month_start), "date_to": str(self.month_end)})
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_tax_codes_screen_stays_open_for_every_country(self):
        # شاشة عامة: البلد غير المصري يُدخل أكواده الضريبية بنفسه.
        resp = self.client.get(TAX_CODES_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
