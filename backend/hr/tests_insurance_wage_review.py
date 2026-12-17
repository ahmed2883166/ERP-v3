"""مراجعة أجر التأمين: مرة في السنة في شهر المراجعة، وبلا مساس في غيره."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from hr.models import Employee
from hr.services import seed_default_components, seed_default_ruleset, seed_egypt_tax_table
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


class InsuranceWageReviewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from accounting.services import seed_default_chart

        cls.company = create_company_with_setup(name="شركة تأمين")
        activate_core_modules(cls.company)

        seed_default_chart(cls.company)
        roles = seed_default_roles(cls.company)
        branch = cls.company.branches.filter(is_main=True).first()
        cls.user = User.objects.create_user(
            username="hr",
            password="pass1234",
            role=User.Role.ADMIN,
            company=cls.company,
            branch=branch,
        )
        assign_role(cls.user, roles["admin"], cls.company, branch)
        seed_default_ruleset(cls.company)
        seed_default_components(cls.company)
        # بذرة جدول ضريبة الدخل: هجرة بيانات لا يعيد flush أي TransactionTestCase
        # تشغيلها، فالاختبار يبذرها بنفسه بدل الاعتماد على بقائها.
        seed_egypt_tax_table()
        cls.employee = Employee.objects.create(
            company=cls.company,
            code="E1",
            full_name_ar="موظف تجربة",
            branch=branch,
            hire_date=datetime.date(2025, 1, 1),
            basic_salary=Decimal("15000"),
            insurance_wage=Decimal("15000"),
            is_insured=True,
            currency=cls.company.currency,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _raise_salary(self, new_salary, effective_date):
        resp = self.client.post(
            f"/api/hr/employees/{self.employee.pk}/change_salary/",
            {"new_salary": str(new_salary), "effective_date": str(effective_date), "change_type": "annual"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.employee.refresh_from_db()
        return self.employee

    def test_salary_change_outside_review_month_leaves_insurance_wage(self):
        self.company.insurance_wage_policy = "auto"
        self.company.insurance_review_month = 7
        self.company.save()
        self._raise_salary("18000", datetime.date(2026, 3, 1))
        self.assertEqual(self.employee.basic_salary, Decimal("18000.00"))
        self.assertEqual(
            self.employee.insurance_wage, Decimal("15000.00"), "الزيادة خارج شهر المراجعة يجب ألا تمس أجر التأمين"
        )

    def test_salary_change_in_review_month_updates_insurance_wage_when_auto(self):
        self.company.insurance_wage_policy = "auto"
        self.company.insurance_review_month = 7
        self.company.save()
        self._raise_salary("18000", datetime.date(2026, 7, 1))
        self.assertEqual(self.employee.insurance_wage, Decimal("18000.00"))

    def test_review_month_warn_policy_keeps_wage(self):
        self.company.insurance_wage_policy = "warn"
        self.company.insurance_review_month = 7
        self.company.save()
        self._raise_salary("18000", datetime.date(2026, 7, 1))
        self.assertEqual(self.employee.insurance_wage, Decimal("15000.00"))

    def test_no_review_month_set_never_touches_wage(self):
        self.company.insurance_wage_policy = "auto"
        self.company.insurance_review_month = None
        self.company.save()
        self._raise_salary("18000", datetime.date(2026, 7, 1))
        self.assertEqual(self.employee.insurance_wage, Decimal("15000.00"))

    def test_warning_reports_monthly_gap(self):
        from django.utils import timezone

        self.company.insurance_review_month = timezone.localdate().month
        self.company.save()
        self._raise_salary("18000", datetime.date(2026, 3, 1))
        resp = self.client.get(f"/api/hr/employees/{self.employee.pk}/")
        warning = resp.data["insurance_wage_warning"]
        self.assertIsNotNone(warning)
        # الأساسي 18000 يُقصّ عند الحد الأقصى 16700، وأجر التأمين 15000:
        # فرق الوعاء 1700 → موظف 11% = 187.00، صاحب عمل 18.75% = 318.75
        self.assertEqual(Decimal(warning["employee_monthly_gap"]), Decimal("187.00"))
        self.assertEqual(Decimal(warning["employer_monthly_gap"]), Decimal("318.75"))
        self.assertEqual(Decimal(warning["monthly_gap"]), Decimal("505.75"))

    def test_no_warning_outside_review_month(self):
        from django.utils import timezone

        self.company.insurance_review_month = 1 if timezone.localdate().month != 1 else 2
        self.company.save()
        self._raise_salary("18000", datetime.date(2026, 3, 1))
        resp = self.client.get(f"/api/hr/employees/{self.employee.pk}/")
        self.assertIsNone(resp.data["insurance_wage_warning"])

    def test_insurance_below_basic_needs_explicit_confirmation(self):
        resp = self.client.patch(f"/api/hr/employees/{self.employee.pk}/", {"insurance_wage": "10000"}, format="json")
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "insurance_below_basic_confirmation_required")
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.insurance_wage, Decimal("15000.00"))
        resp = self.client.patch(
            f"/api/hr/employees/{self.employee.pk}/",
            {"insurance_wage": "10000"},
            format="json",
            HTTP_X_CONFIRM_INSURANCE_BELOW_BASIC="true",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.insurance_wage, Decimal("10000.00"))

    def test_new_company_defaults_to_january_review(self):
        from core.models import Company

        company = Company.objects.create(name="شركة افتراضي يناير", currency=self.company.currency)
        self.assertEqual(company.insurance_review_month, 1, "الافتراضي بقى يناير")

    def test_data_migration_moves_old_default_to_january_and_keeps_manual_choice(self):
        from importlib import import_module

        from django.apps import apps as global_apps

        from audit.models import AuditLog
        from core.models import Company

        untouched = Company.objects.create(name="شركة لم تغيّر الإعداد", currency=self.company.currency)
        Company.objects.filter(pk=untouched.pk).update(insurance_review_month=7)
        manual = Company.objects.create(name="شركة غيّرت الإعداد يدويًا", currency=self.company.currency)
        Company.objects.filter(pk=manual.pk).update(insurance_review_month=7)
        AuditLog.objects.create(
            company=manual,
            action="update",
            resource_type="company",
            object_id=manual.pk,
            label=manual.name,
            details={"event": "insurance_wage_settings_changed"},
        )
        migration = import_module("core.migrations.0024_insurance_review_month_default_january")
        migration.move_default_to_january(global_apps, None)
        untouched.refresh_from_db()
        manual.refresh_from_db()
        self.assertEqual(untouched.insurance_review_month, 1)
        self.assertEqual(manual.insurance_review_month, 7, "اللي اختار يوليو بنفسه يفضل يوليو")

    def test_settings_change_is_audited(self):
        from audit.models import AuditLog

        resp = self.client.patch(
            f"/api/core/companies/{self.company.pk}/",
            {"insurance_wage_policy": "auto", "insurance_review_month": 7},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(
            AuditLog.objects.filter(company=self.company, details__event="insurance_wage_settings_changed").exists()
        )


class DeductionComponentAccountGuardTests(TestCase):
    """بند استقطاع مربوط بحساب مستحقات المرتبات: تحذير ومنع بلا تأكيد."""

    @classmethod
    def setUpTestData(cls):
        from accounting.services import get_account, seed_default_chart
        from hr.services import seed_default_components, seed_default_ruleset

        cls.company = create_company_with_setup(name="شركة خصم")
        activate_core_modules(cls.company)
        seed_default_chart(cls.company)
        roles = seed_default_roles(cls.company)
        branch = cls.company.branches.filter(is_main=True).first()
        cls.user = User.objects.create_user(
            username="hr2",
            password="pass1234",
            role=User.Role.ADMIN,
            company=cls.company,
            branch=branch,
        )
        assign_role(cls.user, roles["admin"], cls.company, branch)
        seed_default_ruleset(cls.company)
        seed_default_components(cls.company)
        cls.advance = get_account(cls.company, "1150")
        cls.payable = get_account(cls.company, "2200")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create(self, payable, confirm=False):
        body = {
            "code": "DED-T",
            "name_ar": "قسط سلفة",
            "kind": "deduction",
            "method": "fixed",
            "default_value": "500",
            "payable_account": payable.pk,
        }
        extra = {"HTTP_X_CONFIRM_DEDUCTION_ON_PAYROLL_PAYABLE": "true"} if confirm else {}
        return self.client.post("/api/hr/payroll-components/", body, format="json", **extra)

    def test_deduction_on_payroll_payable_needs_confirmation(self):
        resp = self._create(self.payable)
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "deduction_on_payroll_payable_confirmation_required")
        from hr.models import PayrollComponent

        self.assertFalse(PayrollComponent.objects.filter(company=self.company, code="DED-T").exists())

    def test_deduction_on_payroll_payable_saved_with_confirmation(self):
        resp = self._create(self.payable, confirm=True)
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_deduction_on_advance_account_saved_without_confirmation(self):
        resp = self._create(self.advance)
        self.assertEqual(resp.status_code, 201, resp.content)
