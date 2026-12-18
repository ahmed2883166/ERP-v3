"""HR-03: نهاية خدمة بعد ترحيل دورة غير مصروفة تضاعف قسط السلفة في 1150.

ترحيل الدورة يقيّد الأقساط في حساب السلفة قبل الصرف، وتصفيتها مرة أخرى
في نهاية الخدمة تخرج 1150 دائنًا وتترك الدورة عالقة في POSTED (الصرف
يرفض القسط لأنه صار «مدفوعًا»).
"""

import datetime

from django.test import override_settings
from decimal import Decimal

from hr.models import EmployeeLoan
from hr.services import disburse_loan
from hr.tests import HrTestBase


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class EosWithPostedPayrollLoanTests(HrTestBase):
    def _employee_with_disbursed_loan(self):
        employee = self._employee(code="E001", basic="30000", insurance_wage="30000", hire="2024-01-01")
        self._fund("100000")
        loan = EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference="L-EOS",
            issue_date=datetime.date(2026, 12, 1),
            principal=Decimal("6000"),
            installment_count=6,
            installment_amount=Decimal("1000"),
            outstanding_balance=Decimal("6000"),
        )
        # صرف في تاريخ ماضٍ صريح: تاريخ اليوم المثبّت (2027-06-30) يجعل
        # أقساط السلفة تبدأ بعده فلا يلتقطها قسط دورة يناير 2027.
        disburse_loan(
            loan,
            self.cash,
            actor=self.user,
            confirm_negative_treasury=True,
            disbursement_date=datetime.date(2026, 12, 1),
        )
        return employee, loan

    def _create_eos(self, employee):
        return self.client.post(
            "/api/hr/eos-settlements/",
            {
                "employee": employee.pk,
                "termination_date": "2027-03-01",
                "reason": "resignation",
                "unused_leave_days": "60",
            },
            format="json",
        )

    def test_create_refused_while_cycle_with_loan_installment_is_posted_unpaid(self):
        employee, _loan = self._employee_with_disbursed_loan()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        resp = self._create_eos(employee)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("قسط سلفة", str(resp.data))
        # صرف الدورة يرفع الحظر: القسط صار مسددًا والرصيد المتبقي وحده يُخصم.
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self._create_eos(employee)
        self.assertEqual(resp.status_code, 201, resp.content)
        # الدورة (يناير 2027) تستحق فيها دفعتان: قسط الصرف 2026-12-01 وقسط
        # 2027-01-01 (قاعدة الاستحقاق المتأخر: كل قسط استحق حتى نهاية الدورة
        # يُخصم في أول دورة تالية). فبعد الصرف يبقى 6000 - 2000 = 4000.
        # أول قسط يستحق بعد شهر من الصرف (M-050): الصرف 2026-12-01 ← أول قسط
        # 2027-01-01، وهو وحده المستحق بنهاية دورة يناير. فبعد الصرف يبقى
        # 6000 − 1000 = 5000 (لا 4000: لا قسط مستحق في تاريخ الصرف نفسه).
        self.assertEqual(Decimal(resp.data["loan_deduction"]), Decimal("5000.00"))

    def test_post_refused_when_cycle_posted_after_the_draft(self):
        employee, _loan = self._employee_with_disbursed_loan()
        resp = self._create_eos(employee)
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement_id = resp.data["id"]
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        resp = self.client.post(f"/api/hr/eos-settlements/{settlement_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("قسط سلفة", str(resp.data))
