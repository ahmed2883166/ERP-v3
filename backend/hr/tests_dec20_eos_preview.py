"""معاينة تسوية نهاية الخدمة: نفس أرقام الإنشاء من نفس الدالة.

المعاينة أُضيفت لأن المستخدم كان لازم ينشئ التسوية (ويحفظها في الدفاتر
كمسودة) عشان يعرف المبلغ. الخطر أن تُحسب المعاينة بحساب ثانٍ يفترق عن
المحفوظ، فالاختبارات هنا تُثبت التساوي في الحالات التي تفرّق الحساب:
بلا سقف، وبالسقف مفعّلًا، وبمدة خدمة مختلفة.
"""

import datetime
from decimal import Decimal

from django.test import override_settings
from rest_framework.test import APIClient

from core.models import User
from hr.models import EmployeeLoan, EndOfServiceSettlement, LeaveRequest
from hr.services import accumulated_annual_leave, disburse_loan, leave_policy_for
from hr.tests import HrTestBase

URL = "/api/hr/eos-settlements/"
PREVIEW_URL = "/api/hr/eos-settlements/preview/"
# الحقول الرقمية التي يجب أن تتطابق حرفيًا بين المعاينة والمحفوظ.
MONEY_FIELDS = (
    "years_of_service",
    "months_due",
    "salary_snapshot",
    "eos_amount",
    "unused_leave_days",
    "unused_leave_amount",
    "loan_deduction",
    "loan_carryover",
    "net_amount",
)


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class EosPreviewTests(HrTestBase):
    def _preview(self, employee, termination_date, reason="resignation", unused=None):
        params = {"employee": employee.pk, "termination_date": termination_date, "reason": reason}
        if unused is not None:
            params["unused_leave_days"] = unused
        resp = self.client.get(PREVIEW_URL, params)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()

    def _create(self, employee, termination_date, reason="resignation", unused=None):
        body = {"employee": employee.pk, "termination_date": termination_date, "reason": reason}
        if unused is not None:
            body["unused_leave_days"] = unused
        resp = self.client.post(URL, body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.json()

    def _assert_same_numbers(self, preview, saved, label):
        for field in MONEY_FIELDS:
            self.assertEqual(
                Decimal(str(preview[field])),
                Decimal(str(saved[field])),
                f"{label}: {field} في المعاينة {preview[field]} والمحفوظ {saved[field]}",
            )

    def test_preview_matches_saved_without_cap(self):
        employee = self._employee(code="E001", basic="30000", hire="2020-01-01")
        preview = self._preview(employee, "2027-03-01", unused="45")
        saved = self._create(employee, "2027-03-01", unused="45")
        self._assert_same_numbers(preview, saved, "بلا سقف")
        # المعاينة نفسها لم تنشئ مستندًا: الإنشاء وقع بعدها ونجح.
        self.assertEqual(EndOfServiceSettlement.objects.filter(employee=employee).count(), 1)

    def test_preview_matches_saved_when_cap_flag_is_on(self):
        employee = self._employee(code="E002", basic="30000", hire="2020-01-01")
        termination = "2027-03-01"
        # إجازة معتمدة تُنقص المتاح للاستخدام دون أن تُنقص المستحق المدفوع.
        LeaveRequest.objects.create(
            employee=employee,
            kind=LeaveRequest.Kind.ANNUAL,
            start_date=datetime.date(2027, 1, 3),
            end_date=datetime.date(2027, 2, 11),
            days=Decimal("30"),
            status=LeaveRequest.Status.APPROVED,
        )
        accrued = accumulated_annual_leave(employee, end_date=datetime.date(2027, 3, 1))
        open_preview = self._preview(employee, termination, unused=str(accrued))
        self.assertEqual(Decimal(open_preview["unused_leave_days"]), Decimal(accrued), "بلا سقف يُدفع المستحق كاملًا")

        policy = leave_policy_for(self.company)
        policy.cap_applies_to_settlement = True
        policy.save(update_fields=("cap_applies_to_settlement",))

        preview = self._preview(employee, termination, unused=str(accrued))
        self.assertLess(
            Decimal(preview["unused_leave_days"]),
            Decimal(accrued),
            "السقف مفعّل: الأيام المدفوعة لازم تنزل للمتاح للاستخدام",
        )
        saved = self._create(employee, termination, unused=str(accrued))
        self._assert_same_numbers(preview, saved, "بالسقف")

    def test_preview_matches_saved_for_different_service_length(self):
        short = self._employee(code="E003", basic="30000", hire="2024-06-01")
        preview = self._preview(short, "2027-03-01", unused="20")
        saved = self._create(short, "2027-03-01", unused="20")
        self._assert_same_numbers(preview, saved, "خدمة قصيرة")
        # مدة الخدمة نفسها محسوبة في المعاينة، لا صفرًا ولا قيمة افتراضية.
        self.assertLess(Decimal(preview["years_of_service"]), Decimal("3.00"))
        self.assertGreater(Decimal(preview["years_of_service"]), Decimal("2.00"))

    def test_preview_computes_leave_days_when_not_given(self):
        employee = self._employee(code="E004", basic="30000", hire="2020-01-01")
        preview = self._preview(employee, "2027-03-01")
        saved = self._create(employee, "2027-03-01")
        self._assert_same_numbers(preview, saved, "بدون تمرير أيام الإجازة")

    def test_preview_matches_saved_with_active_loan(self):
        employee = self._employee(code="E008", basic="30000", hire="2020-01-01")
        self._fund("100000")
        loan = EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference="L-PREVIEW",
            issue_date=datetime.date(2026, 12, 1),
            principal=Decimal("6000"),
            installment_count=6,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("6000"),
        )
        disburse_loan(
            loan,
            self.cash,
            actor=self.user,
            confirm_negative_treasury=True,
            disbursement_date=datetime.date(2026, 12, 1),
        )
        preview = self._preview(employee, "2027-03-01", unused="45")
        saved = self._create(employee, "2027-03-01", unused="45")
        self._assert_same_numbers(preview, saved, "بسلفة قائمة")
        self.assertGreater(Decimal(preview["loan_deduction"]), Decimal("0"), "السلفة لازم تظهر خصمًا في المعاينة")

    def test_preview_does_not_create_a_settlement(self):
        employee = self._employee(code="E005", basic="30000", hire="2020-01-01")
        self._preview(employee, "2027-03-01", unused="10")
        self.assertFalse(EndOfServiceSettlement.objects.filter(employee=employee).exists())

    def test_preview_warns_about_existing_settlement_instead_of_failing(self):
        employee = self._employee(code="E006", basic="30000", hire="2020-01-01")
        self._create(employee, "2027-03-01", unused="10")
        preview = self._preview(employee, "2027-03-01", unused="10")
        self.assertTrue(preview["warnings"], "تسوية سابقة لازم تظهر كتحذير في المعاينة")

    def test_preview_requires_create_permission(self):
        employee = self._employee(code="E007", basic="30000", hire="2020-01-01")
        outsider = User.objects.create_user(
            username="eos-preview-nobody",
            password="<redacted>",
            role=User.Role.HR,
            company=self.company,
            branch=self.branch,
        )
        client = APIClient()
        client.force_authenticate(user=outsider)
        resp = client.get(PREVIEW_URL, {"employee": employee.pk, "termination_date": "2027-03-01"})
        self.assertEqual(resp.status_code, 403, resp.content)
