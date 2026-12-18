"""بند M-059 (مراجعة 18/12) — تعديل حالة الخدمة مباشرة يتجاوز نهاية الخدمة.

`employment_status` وتواريخ التعيين/الإنهاء/المعاش كانت قابلة للكتابة من
شاشة الموظف حتى بعد ترحيل تسوية نهاية الخدمة: يتحول الموظف إلى «على رأس
العمل» أو تتغيّر نهاية خدمته بينما التسوية والمكافأة والقيد كما هي.
"""

import datetime
from decimal import Decimal

from hr.models import EndOfServiceSettlement
from hr.tests import HrTestBase

URL = "/api/hr/employees/"


class ServiceStateLockTests(HrTestBase):
    def _posted_settlement(self, employee):
        return EndOfServiceSettlement.objects.create(
            company=self.company,
            employee=employee,
            termination_date=datetime.date(2027, 6, 30),
            reason=EndOfServiceSettlement.Reason.TERMINATION,
            status=EndOfServiceSettlement.Status.POSTED,
            years_of_service=Decimal("5"),
            months_due=Decimal("60"),
            salary_snapshot=Decimal("10000"),
            eos_amount=Decimal("50000"),
            unused_leave_days=Decimal("0"),
            unused_leave_amount=Decimal("0"),
            loan_deduction=Decimal("0"),
            net_amount=Decimal("50000"),
        )

    def test_status_change_is_refused_after_a_posted_settlement(self):
        employee = self._employee(code="E921")
        employee.employment_status = employee.EmploymentStatus.RESIGNED
        employee.termination_date = datetime.date(2027, 6, 30)
        employee.save(update_fields=["employment_status", "termination_date"])
        self._posted_settlement(employee)
        resp = self.client.patch(
            f"{URL}{employee.pk}/", {"employment_status": "permanent"}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        employee.refresh_from_db()
        self.assertNotEqual(employee.employment_status, "permanent")

    def test_termination_date_change_is_refused_after_a_posted_settlement(self):
        employee = self._employee(code="E922")
        self._posted_settlement(employee)
        resp = self.client.patch(
            f"{URL}{employee.pk}/", {"termination_date": "2027-07-31"}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_status_change_is_allowed_without_a_settlement(self):
        employee = self._employee(code="E923")
        resp = self.client.patch(
            f"{URL}{employee.pk}/", {"employment_status": "permanent"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_paid_settlement_locks_the_service_state_too(self):
        employee = self._employee(code="E924")
        employee.employment_status = employee.EmploymentStatus.RESIGNED
        employee.termination_date = datetime.date(2027, 6, 30)
        employee.save(update_fields=["employment_status", "termination_date"])
        settlement = self._posted_settlement(employee)
        settlement.status = EndOfServiceSettlement.Status.PAID
        settlement.save(update_fields=["status"])
        resp = self.client.patch(
            f"{URL}{employee.pk}/", {"employment_status": "permanent"}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_hire_date_change_is_refused_after_a_posted_settlement(self):
        employee = self._employee(code="E925")
        employee.employment_status = employee.EmploymentStatus.RESIGNED
        employee.termination_date = datetime.date(2027, 6, 30)
        employee.save(update_fields=["employment_status", "termination_date"])
        self._posted_settlement(employee)
        resp = self.client.patch(f"{URL}{employee.pk}/", {"hire_date": "2026-02-01"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_noop_update_passes_after_a_posted_settlement(self):
        employee = self._employee(code="E926")
        employee.employment_status = employee.EmploymentStatus.RESIGNED
        employee.termination_date = datetime.date(2027, 6, 30)
        employee.save(update_fields=["employment_status", "termination_date"])
        self._posted_settlement(employee)
        # نفس القيم (PUT كامل بلا تغيير فعلي) لازم يعدّي: القفل على التغيير لا الحفظ.
        resp = self.client.patch(
            f"{URL}{employee.pk}/",
            {
                "employment_status": employee.employment_status,
                "termination_date": str(employee.termination_date),
                "hire_date": str(employee.hire_date),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_clean_blocks_direct_admin_style_write(self):
        from django.core.exceptions import ValidationError

        employee = self._employee(code="E927")
        employee.employment_status = employee.EmploymentStatus.RESIGNED
        employee.termination_date = datetime.date(2027, 6, 30)
        employee.save(update_fields=["employment_status", "termination_date"])
        self._posted_settlement(employee)
        employee.employment_status = employee.EmploymentStatus.PERMANENT
        with self.assertRaises(ValidationError):
            employee.full_clean()


class RehireTests(HrTestBase):
    """إعادة تعيين نفس الشخص: رقم قومي مكرر مسموح للسجل المغلق بتسوية فقط."""

    def _closed_with_settlement(self, code, national_id):
        employee = self._employee(code=code)
        employee.national_id = national_id
        employee.employment_status = employee.EmploymentStatus.RESIGNED
        employee.termination_date = datetime.date(2027, 6, 30)
        employee.save()
        EndOfServiceSettlement.objects.create(
            company=self.company,
            employee=employee,
            termination_date=datetime.date(2027, 6, 30),
            reason=EndOfServiceSettlement.Reason.RESIGNATION,
            status=EndOfServiceSettlement.Status.POSTED,
            years_of_service=Decimal("5"),
            months_due=Decimal("60"),
            salary_snapshot=Decimal("10000"),
            eos_amount=Decimal("30000"),
            unused_leave_days=Decimal("0"),
            unused_leave_amount=Decimal("0"),
            loan_deduction=Decimal("0"),
            net_amount=Decimal("30000"),
        )
        return employee

    def _new_employee(self, code, national_id, previous=None):
        body = {
            "code": code,
            "full_name_ar": "موظف معاد تعيينه",
            "branch": self.branch.pk,
            "hire_date": "2027-08-01",
            "basic_salary": "10000",
            "currency": self.company.currency.pk,
            "national_id": national_id,
            "is_insured": False,
            "insurance_wage": "0",
        }
        if previous is not None:
            body["previous_employee"] = previous.pk
        return self.client.post(URL, body, format="json")

    def test_rehire_of_a_closed_settled_employee_is_accepted(self):
        old = self._closed_with_settlement("E931", "29001011234567")
        resp = self._new_employee("E932", "29001011234567", previous=old)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["previous_employee"], old.pk)

    def test_rehire_without_a_previous_link_still_rejected_when_the_old_record_is_open(self):
        self._employee(code="E933")
        open_employee = self._employee(code="E934")
        open_employee.national_id = "29001011234599"
        open_employee.save()
        resp = self._new_employee("E935", "29001011234599")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("national_id", resp.data)

    def test_previous_record_without_a_settlement_is_rejected(self):
        old = self._employee(code="E936")
        old.national_id = "29001011234500"
        old.employment_status = old.EmploymentStatus.RESIGNED
        old.termination_date = datetime.date(2027, 6, 30)
        old.save()
        resp = self._new_employee("E937", "29001011234500", previous=old)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("previous_employee", resp.data)

    def test_database_rejects_two_open_records_with_the_same_national_id(self):
        from django.db import IntegrityError, transaction

        from hr.models import Employee

        first = self._employee(code="E971")
        first.national_id = "29001011234511"
        first.save()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Employee.objects.create(
                    company=self.company,
                    code="E972",
                    full_name_ar="سجل مكرر",
                    branch=self.branch,
                    hire_date=datetime.date(2026, 1, 1),
                    basic_salary=Decimal("10000"),
                    currency=self.company.currency,
                    is_insured=False,
                    insurance_wage=Decimal("0"),
                    national_id="29001011234511",
                )

    def test_rehire_cycle_is_refused(self):
        old = self._closed_with_settlement("E973", "29001011234522")
        first = self._new_employee("E974", "29001011234522", previous=old)
        self.assertEqual(first.status_code, 201, first.content)
        new_id = first.data["id"]
        # محاولة جعل السجل القديم يعود للسجل الجديد: دورة A → B → A.
        resp = self.client.patch(f"{URL}{old.pk}/", {"previous_employee": new_id}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_previous_record_with_a_different_national_id_is_refused(self):
        old = self._closed_with_settlement("E975", "29001011234533")
        resp = self._new_employee("E976", "29001011234599", previous=old)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("national_id", resp.data)
