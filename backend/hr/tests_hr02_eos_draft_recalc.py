"""HR-02: مسودة نهاية الخدمة تعيد احتساب المبلغ مع تغيّر مدخلاته.

المبلغ وmonths_due لقطات محسوبة؛ تعديل سبب الانتهاء أو تاريخه أو أيام
الإجازة كان يترك المبلغ على مدخلاته القديمة (45,000 بعد تحويل السبب إلى
استقالة بدل 30,000)، والمسودة القديمة كانت تُرحَّل كما هي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from core.services import create_fiscal_year
from hr.models import Employee
from hr.services import end_of_service_amount, salary_for_date
from hr.tests import make_company
from treasury.models import TreasuryAccount


class SaudiEosTestBase(TestCase):
    """قاعدة سعودية: مكافأة نهاية الخدمة م84/85 (نصف شهر لكل سنة ثم شهر)."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user, cls.roles = make_company(country="SA")
        create_fiscal_year(cls.company, 2027)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _employee(self, code="E001", basic="10000", hire="2020-01-01"):
        return Employee.objects.create(
            company=self.company,
            code=code,
            full_name_ar="موظف اختبار",
            branch=self.branch,
            hire_date=datetime.date.fromisoformat(hire),
            basic_salary=Decimal(basic),
            currency=self.company.currency,
        )

    # آخر يوم خدمة شاملًا: 2026-12-31 هو نهاية 7 سنوات بالضبط لمن عُيّن
    # 2020-01-01 (2027-01-01 صار «7 سنوات + يوم» بعد تصحيح يوم النهاية).
    def _create(self, employee, termination_date="2026-12-31", reason="termination", unused_leave_days="0"):
        return self.client.post(
            "/api/hr/eos-settlements/",
            {
                "employee": employee.pk,
                "termination_date": termination_date,
                "reason": reason,
                "unused_leave_days": unused_leave_days,
            },
            format="json",
        )


class EosDraftRecalculationTests(SaudiEosTestBase):
    def test_reason_change_recomputes_amount(self):
        employee = self._employee(hire="2020-01-01")
        resp = self._create(employee, reason="termination")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["eos_amount"]), Decimal("45000.00"))
        settlement_id = resp.data["id"]
        resp = self.client.patch(f"/api/hr/eos-settlements/{settlement_id}/", {"reason": "resignation"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["reason"], "resignation")
        self.assertEqual(Decimal(resp.data["eos_amount"]), Decimal("30000.00"))
        self.assertEqual(Decimal(resp.data["net_amount"]), Decimal("30000.00"))

    def test_termination_date_change_recomputes_amount(self):
        employee = self._employee(hire="2015-01-01")
        resp = self._create(employee, termination_date="2027-12-31")
        self.assertEqual(resp.status_code, 201, resp.content)
        old_amount = Decimal(resp.data["eos_amount"])
        settlement_id = resp.data["id"]
        new_date = datetime.date(2027, 1, 2)
        expected = Decimal(
            end_of_service_amount(
                employee,
                end_date=new_date,
                salary=salary_for_date(employee, new_date),
                reason="termination",
            )["amount"]
        )
        resp = self.client.patch(
            f"/api/hr/eos-settlements/{settlement_id}/", {"termination_date": "2027-01-02"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["eos_amount"]), expected)
        self.assertNotEqual(Decimal(resp.data["eos_amount"]), old_amount)

    def test_unused_leave_days_change_recomputes_amount(self):
        employee = self._employee()
        resp = self._create(employee, unused_leave_days="0")
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement_id = resp.data["id"]
        resp = self.client.patch(
            f"/api/hr/eos-settlements/{settlement_id}/", {"unused_leave_days": "15"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["unused_leave_amount"]), Decimal("5000.00"))
        self.assertEqual(Decimal(resp.data["net_amount"]), Decimal("50000.00"))

    def test_post_refused_when_salary_changed_after_draft(self):
        employee = self._employee(hire="2020-01-01")
        resp = self._create(employee)
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement_id = resp.data["id"]
        Employee.objects.filter(pk=employee.pk).update(basic_salary=Decimal("20000"))
        resp = self.client.post(f"/api/hr/eos-settlements/{settlement_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_recalculate_refused_after_posting(self):
        employee = self._employee(hire="2020-01-01")
        resp = self._create(employee)
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement_id = resp.data["id"]
        resp = self.client.post(f"/api/hr/eos-settlements/{settlement_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.patch(f"/api/hr/eos-settlements/{settlement_id}/", {"reason": "resignation"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
