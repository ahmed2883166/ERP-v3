"""نصيب عدم الأجر لكل تاريخ — نطاق مصغّر: نصف اليوم الصريح على تاريخ واحد.

- نصف يوم صريح (أيام أقل من 1 على تاريخ واحد) يُخصم نصيبه لا يومًا كاملًا.
- الإجازة متعددة الأيام (ومنها العابرة للشهور) تبقى كما كانت: وحدة لكل
  تاريخ تقويمي تغطيه، بلا توزيع متوسط لأيام العمل.
- إجازة تغطي الشهر كله (27 يوم عمل على 30 تاريخًا) = شهر بلا أجر: صفر أجر.
- غياب مسجَّل في يوم إجازة نصفية يبقى يومًا كاملًا (الغياب له الأولوية).
- غياب الشهر كله (ABSENT) لا يُسقط التأمين: تصنيف الحضور القديم باقٍ في
  أيام الاستحقاق وحدها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from hr.models import AttendanceRecord, Employee, LeaveRequest, PayrollResult
from hr.services import assign_default_components, seed_company_hr_defaults
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


class UnpaidShareMatrixTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name=unique_company_name())
        cls.company.prevent_self_approval = False
        cls.company.save(update_fields=["prevent_self_approval"])
        activate_core_modules(cls.company)
        seed_default_chart(cls.company)
        create_fiscal_year(cls.company, 2027)
        roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.user = User.objects.create_user(
            username="hr-share-matrix",
            password="pass1234",
            role=User.Role.ADMIN,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.user, roles["admin"], cls.company, cls.branch)
        seed_company_hr_defaults(cls.company)
        cls.employee = Employee.objects.create(
            company=cls.company,
            code="SH1",
            full_name_ar="موظف أنصبة",
            branch=cls.branch,
            hire_date=datetime.date(2025, 1, 1),
            basic_salary=Decimal("10000"),
            insurance_wage=Decimal("10000"),
            is_insured=True,
            currency=cls.company.currency,
        )
        assign_default_components(cls.employee)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _approved_leave(self, start, end, days):
        return LeaveRequest.objects.create(
            employee=self.employee,
            kind=LeaveRequest.Kind.UNPAID,
            start_date=start,
            end_date=end,
            days=Decimal(str(days)),
            status=LeaveRequest.Status.APPROVED,
        )

    def _calculate(self, start, end):
        resp = self.client.post(
            "/api/hr/payroll-cycles/", {"period_start": start, "period_end": end, "payment_date": end}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        cycle_id = resp.data["id"]
        resp = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/calculate/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return PayrollResult.objects.get(cycle_id=cycle_id, employee=self.employee)

    def _line(self, result, code):
        return result.lines.filter(code_snapshot=code).first()

    def test_full_month_leave_of_27_workdays_zeroes_pay(self):
        self._approved_leave(datetime.date(2027, 3, 1), datetime.date(2027, 3, 31), "27")
        result = self._calculate("2027-03-01", "2027-03-31")
        # الشهر كله إجازة: صفر أجر لا 1,000 جنيه متبقية.
        self.assertEqual(self._line(result, "BASIC").amount, Decimal("0"))

    def test_full_month_absence_does_not_drop_insurance(self):
        for day in range(1, 32):
            AttendanceRecord.objects.create(
                employee=self.employee,
                work_date=datetime.date(2027, 3, day),
                status=AttendanceRecord.Status.ABSENT,
            )
        result = self._calculate("2027-03-01", "2027-03-31")
        self.assertEqual(self._line(result, "BASIC").amount, Decimal("0"))
        # الغياب لا يُسقط التأمين من تلقاء نفسه (خلاف الإجازة بدون أجر).
        self.assertIsNotNone(self._line(result, "INS-EMP"))

    def test_month_of_single_date_half_days_deducts_shares(self):
        # 20 يوم عمل، كل يوم طلب نصف يوم مستقل: 10 وحدات من 30.
        for day in range(1, 27):
            work_date = datetime.date(2027, 3, day)
            if work_date.weekday() == 4:  # الجمعة
                continue
            if work_date.day > 26:
                break
            self._approved_leave(work_date, work_date, "0.5")
        result = self._calculate("2027-03-01", "2027-03-31")
        basic = self._line(result, "BASIC")
        self.assertIsNotNone(basic)
        self.assertLess(basic.amount, Decimal("10000"))
        self.assertGreater(basic.amount, Decimal("0"))
        self.assertIsNotNone(self._line(result, "INS-EMP"))

    def test_thirty_one_independent_half_days_deduct_working_days_only(self):
        # 31 طلب نصف يوم مستقل، لكن الجمعة يوم راحة (بند M-061): 27 يوم عمل
        # × 0.5 = 13.5 وحدة من 30، لا 15.5.
        for day in range(1, 32):
            self._approved_leave(datetime.date(2027, 3, day), datetime.date(2027, 3, day), "0.5")
        result = self._calculate("2027-03-01", "2027-03-31")
        self.assertEqual(self._line(result, "BASIC").amount, Decimal("5500.00"))
        self.assertIsNotNone(self._line(result, "INS-EMP"))

    def test_full_absence_wins_over_half_day_leave_on_same_date(self):
        self._approved_leave(datetime.date(2027, 3, 10), datetime.date(2027, 3, 10), "0.5")
        AttendanceRecord.objects.create(
            employee=self.employee,
            work_date=datetime.date(2027, 3, 10),
            status=AttendanceRecord.Status.ABSENT,
        )
        result = self._calculate("2027-03-01", "2027-03-31")
        self.assertEqual(self._line(result, "BASIC").amount, Decimal("9666.67"))

    def test_february_half_day_uses_the_same_thirty_day_scale(self):
        self._approved_leave(datetime.date(2027, 2, 10), datetime.date(2027, 2, 10), "0.5")
        result = self._calculate("2027-02-01", "2027-02-28")
        self.assertEqual(self._line(result, "BASIC").amount, Decimal("9833.33"))

    def test_leave_crossing_month_start_counts_only_days_inside_period(self):
        self._approved_leave(datetime.date(2027, 2, 28), datetime.date(2027, 3, 5), "6")
        result = self._calculate("2027-03-01", "2027-03-31")
        # 5 تواريخ داخل مارس، منها الجمعة 5 مارس (راحة، بند M-061) = 4 وحدات.
        self.assertEqual(self._line(result, "BASIC").amount, Decimal("8666.67"))


class LeaveDaysInputValidationTests(TestCase):
    """كسر غير مدعوم على مدى أطول من يوم يُرفض عند الإدخال، والأيام الصحيحة تمرّ."""

    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="leave-input", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.employee = Employee.objects.create(
            company=self.company,
            branch=self.branch,
            code="LI1",
            full_name_ar="موظف إدخال",
            hire_date=datetime.date(2025, 1, 1),
            currency=self.company.currency,
            basic_salary=Decimal("10000"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _post(self, start, end, days=None):
        body = {
            "employee": self.employee.pk,
            "kind": "unpaid",
            "start_date": start,
            "end_date": end,
        }
        if days is not None:
            body["days"] = days
        return self.client.post("/api/hr/leave-requests/", body, format="json")

    def test_fractional_days_on_multi_date_range_is_refused(self):
        resp = self._post("2027-03-01", "2027-03-07", "0.5")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مشتق", str(resp.content, "utf-8"))

    def test_integer_days_less_than_working_days_is_refused(self):
        # 5 أيام على مدى فيه 6 أيام عمل: التقليل هو عيب M-062 نفسه.
        resp = self._post("2027-03-01", "2027-03-07", "5")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("6", str(resp.content, "utf-8"))
        # والعدد المشتق نفسه يُقبل.
        resp = self._post("2027-03-01", "2027-03-07", "6")
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_single_date_half_day_is_accepted(self):
        resp = self._post("2027-03-02", "2027-03-02", "0.5")
        self.assertEqual(resp.status_code, 201, resp.content)
