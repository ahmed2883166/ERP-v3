"""حارس قاعدة: اختبار يحسب مرتبات لا يعتمد على بقاء بذور هجرة بيانات.

`TransactionTestCase` يفرّغ القاعدة، و`flush` يعيد تشغيل إشارات
post_migrate وحدها — لا هجرات البيانات. فبذرة جدول ضريبة الدخل
(`hr/0002_seed_egypt_tax_table`) تُمحى ولا تعود، وأي اختبار يحسب مرتبات
بعدها يفشل بخطأ يوهم بعطل في الكود.

القاعدة: من يحتاج البذر يبذره بنفسه (`seed_egypt_tax_table` آمنة عند
التكرار). الترتيب هنا مقصود: الكلاس (A) يفرّغ القاعدة أولًا، ثم (B) يبني
شركة بأقل بذر ممكن ويحسب مرتبات.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from hr.models import Employee, PayrollResult, TaxTableVersion
from hr.services import seed_default_components, seed_default_ruleset, seed_egypt_tax_table
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


class AFlushTheDatabaseTests(TransactionTestCase):
    """يفرّغ القاعدة عمدًا — لا يعتمد على أي بذر."""

    def test_flush_happens_here(self):
        self.assertTrue(True)


class BPayrollAfterTheFlushTests(TestCase):
    """شركة بأقل بذر ممكن: بدون HrTestBase (التي تبذر عبر make_company)."""

    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة بذر")
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        create_fiscal_year(cls.company, 2027)
        cls.user = User.objects.create_user(
            username="seed-admin", password="x", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.user, roles["admin"], cls.company, cls.branch)
        seed_default_ruleset(cls.company)
        seed_default_components(cls.company)
        # البذر الصريح موضوع الاختبار: بدونه يفشل الاحتساب بعد أي flush.
        seed_egypt_tax_table()
        cls.employee = Employee.objects.create(
            company=cls.company,
            code="E-SEED",
            full_name_ar="موظف بذر",
            branch=cls.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("10000"),
            insurance_wage=Decimal("10000"),
            is_insured=True,
            currency=cls.company.currency,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_tax_table_seed_exists_after_a_flush(self):
        self.assertTrue(
            TaxTableVersion.objects.filter(tax_table__code="EG_INCOME_TAX").exists(),
            "بذرة جدول ضريبة الدخل غابت بعد flush — الاختبار يعتمد على هجرة بيانات",
        )

    def test_payroll_calculation_works_after_a_flush(self):
        ruleset = self.company.payrollruleset_set.first()
        resp = self.client.post(
            "/api/hr/payroll-cycles/",
            {
                "period_start": "2027-01-01",
                "period_end": "2027-01-31",
                "payment_date": "2027-02-05",
                "rule_set": ruleset.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        cycle_id = resp.data["id"]
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/calculate/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=self.employee)
        self.assertGreater(result.net_pay, Decimal("0"))
