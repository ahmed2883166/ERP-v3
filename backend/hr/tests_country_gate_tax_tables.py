"""الجداول الضريبية محصورة ببلد الشركة: مصر ترى المصري، والسعودية السعودي.

جدول ضريبة الدخل المصري بند مصري، وجدول GOSI سعودي. القاعدة في
core/country_features (assert_item_country)، والتصفية على الخادم: قائمة
الجداول والإصدارات ببلد الشركة، وجلب جدول بلد آخر بالمعرّف لا يجده.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from hr.models import TaxTable, TaxTableVersion
from hr.tests import make_company

TABLES_URL = "/api/hr/tax-tables/"
VERSIONS_URL = "/api/hr/tax-table-versions/"


def as_list(payload):
    return payload["results"] if isinstance(payload, dict) else payload


def saudi_table():
    table, _ = TaxTable.objects.get_or_create(
        code="SA_GOSI",
        defaults={"country": "SA", "name_ar": "اشتراكات GOSI — السعودية", "law_reference": "نظام التأمينات"},
    )
    TaxTableVersion.objects.get_or_create(
        tax_table=table,
        valid_from=datetime.date(2024, 7, 3),
        defaults={
            "valid_to": None,
            "annual_personal_exemption": Decimal("0"),
            "bracket_groups": [],
        },
    )
    return table


class EgyptTaxTableScopeTests(TestCase):
    """شركة مصر: الجداول المصرية فقط."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user, cls.roles = make_company(country="EG", currency="EGP")
        cls.sa_table = saudi_table()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_list_shows_only_egyptian_tables(self):
        resp = self.client.get(TABLES_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        codes = {row["code"] for row in as_list(resp.data)}
        self.assertIn("EG_INCOME_TAX", codes)
        self.assertNotIn("SA_GOSI", codes)

    def test_retrieving_a_saudi_table_by_id_is_not_found(self):
        resp = self.client.get(f"{TABLES_URL}{self.sa_table.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("السعودية", str(resp.data["detail"]))

    def test_versions_list_excludes_saudi_versions(self):
        resp = self.client.get(VERSIONS_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        table_ids = {row["tax_table"] for row in as_list(resp.data)}
        self.assertNotIn(self.sa_table.pk, table_ids)

    def test_adding_a_saudi_version_is_rejected(self):
        # إضافة الإصدارات للمشرف العام — والفحص هنا فحص بلد، لا صلاحية.
        from core.models import User

        root = User.objects.create_superuser(username="root", password="pass1234")
        client = APIClient()
        client.force_authenticate(user=root)
        resp = client.post(
            f"{VERSIONS_URL}?company={self.company.pk}",
            {
                "tax_table": self.sa_table.pk,
                "valid_from": "2030-01-01",
                "annual_personal_exemption": "0",
                "bracket_groups": [],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("tax_table", resp.data)


class SaudiTaxTableScopeTests(TestCase):
    """شركة السعودية: لا ترى جدول ضريبة الدخل المصري."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user, cls.roles = make_company(country="SA", currency="SAR")
        cls.sa_table = saudi_table()
        cls.eg_table = TaxTable.objects.get(code="EG_INCOME_TAX")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_list_shows_only_saudi_tables(self):
        resp = self.client.get(TABLES_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        codes = {row["code"] for row in as_list(resp.data)}
        self.assertIn("SA_GOSI", codes)
        self.assertNotIn("EG_INCOME_TAX", codes)

    def test_retrieving_the_egyptian_table_by_id_is_not_found(self):
        resp = self.client.get(f"{TABLES_URL}{self.eg_table.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("مصر", str(resp.data["detail"]))

    def test_versions_list_excludes_egyptian_versions(self):
        resp = self.client.get(VERSIONS_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        table_ids = {row["tax_table"] for row in as_list(resp.data)}
        self.assertNotIn(self.eg_table.pk, table_ids)
