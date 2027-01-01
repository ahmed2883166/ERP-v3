"""اختبارات بقايا الموارد البشرية: تشفير الهوية والحساب البنكي، رصيد
الإجازات، نهاية الخدمة، شرائح GOSI المتصاعدة، المكافآت والجزاءات."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from hr.models import Employee, EmployeeBonus, EmployeeDisciplinary, LeaveRequest
from hr.services import (
    end_of_service_amount,
    leave_balance,
    leave_policy_for,
    seed_company_hr_defaults,
)
from hr.tax_packs import gosi_pension_rate, pack_insurance_config
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


def make_company(country="EG"):
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country=country)
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    seed_company_hr_defaults(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


def make_employee(company, branch, code="E001", hire="2021-01-01", salary="10000", **extra):
    return Employee.objects.create(
        company=company,
        code=code,
        full_name_ar="موظف اختبار",
        branch=branch,
        hire_date=datetime.date.fromisoformat(hire),
        basic_salary=Decimal(salary),
        currency=company.currency,
        **extra,
    )


class EncryptionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def test_national_id_round_trip(self):
        emp = make_employee(self.company, self.branch, national_id="29901011234567", bank_account="EG123456789")
        emp.refresh_from_db()
        self.assertEqual(emp.national_id, "29901011234567")
        self.assertEqual(emp.bank_account, "EG123456789")

    def test_values_encrypted_in_database(self):
        from django.db import connection

        emp = make_employee(self.company, self.branch, national_id="29901011234567", bank_account="EG123456789")
        with connection.cursor() as cur:
            cur.execute("SELECT national_id, bank_account FROM hr_employee WHERE id=%s", [emp.pk])
            raw_national, raw_bank = cur.fetchone()
        self.assertNotIn("29901011234567", raw_national)
        self.assertTrue(raw_national.startswith("enc:v1:"))
        self.assertNotIn("EG123456789", raw_bank)
        self.assertTrue(raw_bank.startswith("enc:v1:"))

    def test_empty_values_stay_empty(self):
        emp = make_employee(self.company, self.branch)
        emp.refresh_from_db()
        self.assertEqual(emp.national_id, "")
        self.assertEqual(emp.bank_account, "")

    def test_old_plaintext_reads_as_is(self):
        # قيمة قديمة بلا بادئة تُقرأ كما هي وتُشفَّر عند أول حفظ.
        from django.db import connection

        emp = make_employee(self.company, self.branch)
        with connection.cursor() as cur:
            cur.execute("UPDATE hr_employee SET national_id='29901011234567' WHERE id=%s", [emp.pk])
        emp.refresh_from_db()
        self.assertEqual(emp.national_id, "29901011234567")
        emp.save()
        emp.refresh_from_db()
        self.assertEqual(emp.national_id, "29901011234567")
        with connection.cursor() as cur:
            cur.execute("SELECT national_id FROM hr_employee WHERE id=%s", [emp.pk])
            self.assertTrue(cur.fetchone()[0].startswith("enc:v1:"))


class LeaveBalanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.employee = make_employee(cls.company, cls.branch)

    def test_default_policy_entitlements(self):
        policy = leave_policy_for(self.company)
        self.assertEqual(policy.annual_days, 21)
        self.assertEqual(policy.sick_days, 7)
        self.assertEqual(policy.emergency_days, 6)
        balance = leave_balance(self.employee, year=2026)
        self.assertEqual(balance["balances"]["annual"]["remaining"], "21.00")
        self.assertEqual(balance["balances"]["sick"]["remaining"], "7.00")

    def test_approved_leave_reduces_balance(self):
        LeaveRequest.objects.create(
            employee=self.employee,
            kind="annual",
            start_date=datetime.date(2026, 3, 1),
            end_date=datetime.date(2026, 3, 5),
            days=Decimal("5"),
            status=LeaveRequest.Status.APPROVED,
        )
        balance = leave_balance(self.employee, year=2026)
        self.assertEqual(balance["balances"]["annual"]["used"], "5.00")
        self.assertEqual(balance["balances"]["annual"]["remaining"], "16.00")

    def test_pending_leave_does_not_reduce_balance(self):
        LeaveRequest.objects.create(
            employee=self.employee,
            kind="annual",
            start_date=datetime.date(2026, 3, 1),
            end_date=datetime.date(2026, 3, 5),
            days=Decimal("5"),
            status=LeaveRequest.Status.PENDING,
        )
        balance = leave_balance(self.employee, year=2026)
        self.assertEqual(balance["balances"]["annual"]["remaining"], "21.00")


class EndOfServiceTests(TestCase):
    # صيغة نصف/شهر كامل هي قاعدة السعودية (م84)؛ مصر في tests_eos_country.
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company(country="SA")

    def test_resignation_less_than_two_years_is_zero(self):
        emp = make_employee(self.company, self.branch, hire="2025-06-01")
        result = end_of_service_amount(emp, end_date=datetime.date(2026, 1, 1), reason="resignation")
        self.assertEqual(result["amount"], "0.00")

    def test_five_years_is_two_and_half_months(self):
        # تعيين 2021-01-01 حتى 2025-12-31 (آخر يوم خدمة شاملًا) = 5 سنوات
        # بالضبط → 2.5 شهر. تاريخ 2026-01-01 بعده صار 5 سنوات ويومًا.
        emp = make_employee(self.company, self.branch, hire="2021-01-01", salary="10000")
        result = end_of_service_amount(emp, end_date=datetime.date(2025, 12, 31))
        self.assertEqual(result["amount"], "25000.00")
        self.assertEqual(result["months_due"], "2.50")

    def test_eight_years_is_five_and_half_months(self):
        emp = make_employee(self.company, self.branch, hire="2018-01-01", salary="10000")
        result = end_of_service_amount(emp, end_date=datetime.date(2025, 12, 31))
        # 5 سنوات أولى × 0.5 + 3 سنوات × 1 = 5.5 شهر.
        self.assertEqual(result["amount"], "55000.00")


class GosiTests(TestCase):
    def test_old_law_fixed_9_percent(self):
        self.assertEqual(gosi_pension_rate("2027-01-01", False), "9")

    def test_new_law_steps_by_date(self):
        self.assertEqual(gosi_pension_rate("2024-12-31", True), "9")
        self.assertEqual(gosi_pension_rate("2025-07-01", True), "9.5")
        self.assertEqual(gosi_pension_rate("2026-07-01", True), "10")
        self.assertEqual(gosi_pension_rate("2027-07-01", True), "10.5")
        self.assertEqual(gosi_pension_rate("2028-07-01", True), "11")
        self.assertEqual(gosi_pension_rate("2030-01-01", True), "11")

    def test_pack_config_new_law_july_2026(self):
        config = pack_insurance_config(
            "SA", is_saudi_national=True, on_date=datetime.date(2026, 7, 15), is_new_law=True
        )
        # معاش 10% + ساند 0.75% = 10.75% موظف.
        self.assertEqual(config["employee_rate"], "10.75")
        # معاش 10% + أخطار 2% + ساند 0.75% = 12.75% صاحب عمل.
        self.assertEqual(config["employer_rate"], "12.75")

    def test_pack_config_old_law_unchanged(self):
        config = pack_insurance_config(
            "SA", is_saudi_national=True, on_date=datetime.date(2026, 7, 15), is_new_law=False
        )
        self.assertEqual(config["employee_rate"], "9.75")
        self.assertEqual(config["employer_rate"], "11.75")

    def test_pack_config_expat_unchanged(self):
        config = pack_insurance_config(
            "SA", is_saudi_national=False, on_date=datetime.date(2026, 7, 15), is_new_law=True
        )
        self.assertEqual(config["employee_rate"], "0")
        self.assertEqual(config["employer_rate"], "2")


class BonusDisciplinaryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.employee = make_employee(cls.company, cls.branch)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_create_bonus_via_api(self):
        resp = self.client.post(
            "/api/hr/employee-bonuses/",
            {
                "employee": self.employee.pk,
                "bonus_date": "2026-12-01",
                "amount": "1500",
                "reason": "أداء ممتاز",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertTrue(EmployeeBonus.objects.filter(employee=self.employee).exists())

    def test_create_disciplinary_via_api(self):
        resp = self.client.post(
            "/api/hr/employee-disciplinary/",
            {
                "employee": self.employee.pk,
                "action_date": "2026-12-01",
                "action": "warning",
                "description": "تأخير متكرر",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertTrue(EmployeeDisciplinary.objects.filter(employee=self.employee).exists())

    def test_bonus_amount_must_be_positive(self):
        # S5-02: مكافأة سالبة أو صفرية تُرفض برسالة تحقق واضحة (400)،
        # لا بخطأ قيد قاعدة البيانات (500).
        for bad_amount in ("-500", "0"):
            resp = self.client.post(
                "/api/hr/employee-bonuses/",
                {
                    "employee": self.employee.pk,
                    "bonus_date": "2026-12-01",
                    "amount": bad_amount,
                    "reason": "اختبار",
                },
                format="json",
            )
            self.assertEqual(resp.status_code, 400, resp.content)
            self.assertIn("amount", resp.data)
            self.assertFalse(EmployeeBonus.objects.filter(employee=self.employee).exists())

    def test_leave_balance_endpoint(self):
        resp = self.client.get(f"/api/hr/employees/{self.employee.pk}/leave_balance/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["balances"]["annual"]["remaining"], "21.00")

    def test_end_of_service_endpoint(self):
        # مصر قانون 14/2025 م172: المكافأة عن مدة ما بعد الستين فقط.
        # ميلاد 1961-01-01 => الستون في 2021-01-01 (تاريخ التعيين)،
        # فمدة ما بعد الستين حتى 2026-01-01 خمس سنوات: نصف شهر × 5
        # × راتب 10,000 = 25,000.
        self.employee.birth_date = datetime.date(1961, 1, 1)
        self.employee.save(update_fields=["birth_date"])
        resp = self.client.get(f"/api/hr/employees/{self.employee.pk}/end_of_service/?end_date=2026-01-01")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["amount"], "25000.00")

    def test_leave_policy_endpoint(self):
        resp = self.client.get(f"/api/hr/leave-policy/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["annual_days"], "21.00")
        resp = self.client.put(f"/api/hr/leave-policy/?company={self.company.pk}", {"annual_days": 30}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["annual_days"], "30.00")

    def test_gosi_flag_is_saudi_only(self):
        # نظام GOSI الجديد بند سعودي: شركة مصر ترفضه (كان يُحفظ لها قبل
        # حصر بنود البلد — انظر hr/tests_country_gate_payroll).
        resp = self.client.patch(f"/api/hr/employees/{self.employee.pk}/", {"is_gosi_new_law": True}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("is_gosi_new_law", resp.data)
        self.employee.refresh_from_db()
        self.assertFalse(self.employee.is_gosi_new_law)
