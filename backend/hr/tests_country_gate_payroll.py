"""بوابة البلد على بنود الموارد البشرية: «سعودي الجنسية» ونظام GOSI وقواعد الوافدين.

البند السعودي لا يظهر في نموذج الموظف لشركة مصر (الواجهة) ولا يُحفظ لها
(السيرفر يرفضه 400) — من جدول بنود البلد الواحد (core/country_features)،
وشركة السعودية تعمل كما كانت.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.country_features import is_feature_available
from hr.models import Employee, PayrollRuleSet
from hr.tests import make_company

EMPLOYEES_URL = "/api/hr/employees/"
RULE_SETS_URL = "/api/hr/payroll-rule-sets/"


def employee_body(company, branch, **extra):
    body = {
        "code": "E100",
        "full_name_ar": "موظف اختبار",
        "branch": branch.pk,
        "hire_date": "2026-01-01",
        "basic_salary": "10000",
        "currency": company.currency.pk,
        "is_insured": True,
        "insurance_wage": "10000",
    }
    body.update(extra)
    return body


class EgyptEmployeeCountryFieldsTests(TestCase):
    """شركة مصر: الجنسية السعودية ونظام GOSI مرفوضان على السيرفر."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user, cls.roles = make_company(country="EG", currency="EGP")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_saudi_nationality_is_rejected(self):
        resp = self.client.post(
            EMPLOYEES_URL, employee_body(self.company, self.branch, is_saudi_national=True), format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("is_saudi_national", resp.data)
        self.assertFalse(Employee.objects.filter(company=self.company, is_saudi_national=True).exists())

    def test_gosi_new_law_is_rejected(self):
        resp = self.client.post(
            EMPLOYEES_URL, employee_body(self.company, self.branch, is_gosi_new_law=True), format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("is_gosi_new_law", resp.data)

    def test_employee_without_saudi_fields_is_created(self):
        resp = self.client.post(EMPLOYEES_URL, employee_body(self.company, self.branch), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertFalse(Employee.objects.get(pk=resp.data["id"]).is_saudi_national)

    def test_patching_saudi_field_on_existing_employee_is_rejected(self):
        resp = self.client.post(EMPLOYEES_URL, employee_body(self.company, self.branch), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.patch(f"{EMPLOYEES_URL}{resp.data['id']}/", {"is_saudi_national": True}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_expat_insurance_configuration_is_rejected(self):
        resp = self.client.post(
            RULE_SETS_URL,
            {
                "country": "EG",
                "name": "قواعد مصر",
                "effective_from": "2030-01-01",
                "configuration": {"insurance_expat": {"min_base": 400, "max_base": 45000}},
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("configuration", resp.data)

    def test_feature_table_says_saudi_payroll_is_not_egypt(self):
        self.assertFalse(is_feature_available("EG", "saudi_payroll"))
        self.assertTrue(is_feature_available("SA", "saudi_payroll"))


class SaudiEmployeeCountryFieldsTests(TestCase):
    """شركة السعودية: البند يظهر ويُحفظ عاديًا."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user, cls.roles = make_company(country="SA", currency="SAR")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_saudi_nationality_is_accepted(self):
        resp = self.client.post(
            EMPLOYEES_URL,
            employee_body(self.company, self.branch, is_saudi_national=True, is_gosi_new_law=True),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        employee = Employee.objects.get(pk=resp.data["id"])
        self.assertTrue(employee.is_saudi_national)
        self.assertTrue(employee.is_gosi_new_law)

    def test_expat_insurance_configuration_is_accepted(self):
        # مجموعة القواعد المبذورة مفتوحة النهاية، فتعديلها هو المسار المتاح
        # (إنشاء مجموعة ثانية بنفس الفترة مرفوض بالتداخل).
        ruleset = PayrollRuleSet.objects.filter(company=self.company).first()
        self.assertIsNotNone(ruleset)
        resp = self.client.patch(
            f"{RULE_SETS_URL}{ruleset.pk}/",
            {"configuration": {"insurance_expat": {"min_base": 400, "max_base": 45000}}},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        ruleset.refresh_from_db()
        self.assertIn("insurance_expat", ruleset.configuration)
