"""زر إعادة التعيين (M-059): سجل جديد بفترة خدمة جديدة، لا تعديل للقديم.

تعديل حالة السجل القديم كان يمسح تاريخ الخروج ويخلط فترتين في سجل واحد،
فتنكسر الأقدمية ورصيد الإجازات وبدل نهاية الخدمة. المسار هنا ينشئ سجلًا
جديدًا ويربطه بالقديم بـ`previous_employee`، ويفتح فترة خدمة جديدة.
"""

import datetime
from decimal import Decimal

from hr.models import EmployeeServicePeriod, EndOfServiceSettlement
from hr.tests import HrTestBase

URL = "/api/hr/employees/{pk}/rehire/"


class RehireTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E-RH", basic="10000", hire="2020-01-01")
        EmployeeServicePeriod.objects.create(employee=self.employee, start_date=datetime.date(2020, 1, 1))
        self.employee.termination_date = datetime.date(2026, 12, 31)
        self.employee.employment_status = self.employee.EmploymentStatus.RESIGNED
        self.employee.save(update_fields=("termination_date", "employment_status"))
        # الحراس الأربعة على previous_employee في Employee.clean() تشترط
        # تسوية نهاية خدمة مرحّلة/مصروفة قبل أي سجل جديد.
        self.settlement = EndOfServiceSettlement.objects.create(
            company=self.company,
            employee=self.employee,
            termination_date=datetime.date(2026, 12, 31),
            status=EndOfServiceSettlement.Status.POSTED,
            years_of_service=Decimal("7.00"),
            months_due=Decimal("3.50"),
            salary_snapshot=Decimal("10000"),
            eos_amount=Decimal("35000"),
            net_amount=Decimal("35000"),
        )

    def _rehire(self, **payload):
        body = {"hire_date": "2027-02-01"}
        body.update(payload)
        return self.client.post(URL.format(pk=self.employee.pk), body, format="json")

    def test_rehire_creates_a_new_record_and_keeps_the_old_one(self):
        resp = self._rehire()
        self.assertEqual(resp.status_code, 201, resp.content)
        successor = self.employee.__class__.objects.get(pk=resp.data["id"])
        self.assertNotEqual(successor.pk, self.employee.pk)
        self.assertEqual(successor.previous_employee_id, self.employee.pk)
        self.assertEqual(successor.hire_date, datetime.date(2027, 2, 1))
        self.assertIsNone(successor.termination_date)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.termination_date, datetime.date(2026, 12, 31))
        self.assertEqual(self.employee.employment_status, self.employee.EmploymentStatus.RESIGNED)

    def test_the_new_record_gets_a_new_service_period(self):
        resp = self._rehire()
        self.assertEqual(resp.status_code, 201, resp.content)
        successor = self.employee.__class__.objects.get(pk=resp.data["id"])
        periods = list(EmployeeServicePeriod.objects.filter(employee=successor).values_list("start_date", flat=True))
        self.assertEqual(periods, [datetime.date(2027, 2, 1)])
        # وفترة الموظف القديم ما اتلمستش.
        old_periods = list(
            EmployeeServicePeriod.objects.filter(employee=self.employee).values_list("start_date", flat=True)
        )
        self.assertEqual(old_periods, [datetime.date(2020, 1, 1)])

    def test_a_new_code_is_generated(self):
        resp = self._rehire()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertNotEqual(resp.data["code"], self.employee.code)

    def test_the_new_basic_salary_can_be_given(self):
        resp = self._rehire(basic_salary="12000")
        self.assertEqual(resp.status_code, 201, resp.content)
        successor = self.employee.__class__.objects.get(pk=resp.data["id"])
        self.assertEqual(successor.basic_salary, Decimal("12000"))

    def test_an_active_employee_cannot_be_rehired(self):
        self.employee.termination_date = None
        self.employee.employment_status = self.employee.EmploymentStatus.PERMANENT
        self.employee.save(update_fields=("termination_date", "employment_status"))
        resp = self._rehire()
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_a_hire_date_before_the_exit_is_refused(self):
        resp = self._rehire(hire_date="2026-06-01")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_a_hire_date_is_required(self):
        resp = self.client.post(URL.format(pk=self.employee.pk), {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_rehire_is_refused_while_the_previous_service_is_not_settled(self):
        """الحارس اللي كان بيتخطى: بلا تسوية مرحّلة مفيش سجل جديد."""
        self.settlement.delete()
        resp = self._rehire()
        self.assertEqual(resp.status_code, 400, resp.content)
        body = resp.content.decode()
        self.assertIn("تسوية نهاية خدمة", body)

    def test_a_second_rehire_from_the_same_record_is_refused(self):
        first = self._rehire()
        self.assertEqual(first.status_code, 201, first.content)
        second = self._rehire()
        self.assertEqual(second.status_code, 400, second.content)
        self.assertIn("أعد التعيين من آخر سجل", second.content.decode())

    def test_an_invalid_date_returns_400_not_500(self):
        resp = self._rehire(hire_date="2027-02-01T00:00:00Z")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_identity_and_bank_details_are_carried_over(self):
        self.employee.national_id = "29001011201234"
        self.employee.bank_name = "بنك مصر"
        self.employee.bank_account = "1234567890"
        self.employee.save(update_fields=("national_id", "bank_name", "bank_account"))
        resp = self._rehire()
        self.assertEqual(resp.status_code, 201, resp.content)
        successor = self.employee.__class__.objects.get(pk=resp.data["id"])
        self.assertEqual(successor.national_id, "29001011201234")
        self.assertEqual(successor.bank_name, "بنك مصر")
        self.assertEqual(successor.bank_account, "1234567890")

    def test_the_device_code_moves_to_the_new_record(self):
        self.employee.device_code = "DEV-7788"
        self.employee.save(update_fields=("device_code",))
        resp = self._rehire()
        self.assertEqual(resp.status_code, 201, resp.content)
        successor = self.employee.__class__.objects.get(pk=resp.data["id"])
        self.employee.refresh_from_db()
        self.assertEqual(successor.device_code, "DEV-7788")
        self.assertEqual(self.employee.device_code, "")
