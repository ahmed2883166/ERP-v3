"""شاشة أنواع المكافآت — بذر نوعَي أداء وعيد، والافتراضي خاضع للضريبة.

القرارات المنفَّذة: نوع المكافأة بند مرتبات (لا كيان مستقل)، خاضع للضريبة
افتراضيًا والمحاسب يعلّم الإعفاء، وطريقة الحساب كما هي في المحرك.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from hr.models import Employee, PayrollComponent
from hr.services import seed_bonus_types, seed_company_hr_defaults
from hr.tests import make_company

URL = "/api/hr/payroll-components/"


class BonusTypeSeedTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, _roles = make_company()

    def _bonus(self):
        return PayrollComponent.objects.filter(company=self.company, code__startswith="BONUS-").order_by("code")

    def test_seed_creates_two_bonus_types_only(self):
        # make_company بتبذر الافتراضات كاملة، فالأنواع موجودة أصلًا.
        bonus = self._bonus()
        self.assertEqual([c.code for c in bonus], ["BONUS-EID", "BONUS-PERF"])
        self.assertEqual([c.name_ar for c in bonus], ["مكافأة عيد", "مكافأة أداء"])
        self.assertEqual(
            {c.method for c in bonus},
            {PayrollComponent.Method.FIXED, PayrollComponent.Method.PERCENT_BASIC},
        )
        for component in bonus:
            self.assertEqual(component.kind, PayrollComponent.Kind.EARNING)
            self.assertTrue(component.affects_taxable_base)
            self.assertFalse(component.affects_insurance_base)
            self.assertIsNotNone(component.expense_account_id)
            self.assertTrue(component.is_active)

    def test_no_end_of_service_type_is_seeded(self):
        codes = set(PayrollComponent.objects.filter(company=self.company).values_list("code", flat=True))
        self.assertNotIn("EOS", codes)
        self.assertNotIn("BONUS-EOS", codes)
        self.assertFalse(
            any("نهاية الخدمة" in c.name_ar for c in PayrollComponent.objects.filter(company=self.company))
        )

    def test_seed_is_idempotent(self):
        seed_bonus_types(self.company)
        seed_bonus_types(self.company)
        self.assertEqual(self._bonus().count(), 2)

    def test_company_hr_defaults_seeds_bonus_types(self):
        # شركة بلا بذرة سابقة تأخذ النوعين من مسار الافتراضات الكامل.
        PayrollComponent.objects.filter(company=self.company, code__startswith="BONUS-").delete()
        seed_company_hr_defaults(self.company)
        self.assertEqual([c.code for c in self._bonus()], ["BONUS-EID", "BONUS-PERF"])


class BonusTypeApiTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, _roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.employee = Employee.objects.create(
            company=self.company,
            code="E-B",
            full_name_ar="موظف مكافأة",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("5000"),
            currency=self.company.currency,
        )

    def _account(self, code):
        from accounting.models import ChartOfAccount

        return ChartOfAccount.objects.filter(company=self.company, code=code).first()

    def _body(self, **overrides):
        body = {
            "company": self.company.pk,
            "code": "BONUS-Q",
            "name_ar": "مكافأة ربع سنوية",
            "kind": PayrollComponent.Kind.EARNING,
            "method": PayrollComponent.Method.PERCENT_BASIC,
            "base": PayrollComponent.Base.BASIC,
            "default_value": "0",
            "expense_account": self._account("6200").pk,
        }
        body.update(overrides)
        return body

    def test_bonus_type_is_taxable_by_default(self):
        resp = self.client.post(URL, self._body(), format="json")
        self.assertEqual(resp.status_code, 201, resp.data)
        component = PayrollComponent.objects.get(pk=resp.data["id"])
        self.assertTrue(component.affects_taxable_base)
        self.assertFalse(component.affects_insurance_base)

    def test_accountant_can_mark_the_exemption(self):
        # الإعفاء بسند مكتوب — الحقل وحده لا يعفي.
        resp = self.client.post(
            URL,
            self._body(
                affects_taxable_base=False,
                tax_exemption_reference="م ١٣ — مكافأة مناسبات اجتماعية جماعية",
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertFalse(PayrollComponent.objects.get(pk=resp.data["id"]).affects_taxable_base)
