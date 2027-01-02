"""مبالغ المكافآت من الشاشة: سطر لكل موظف بمبلغه في طلب واحد.

الشاشة كانت تُدخل قيمة واحدة للدورة كلها ثم سطورًا يدوية واحدًا واحدًا.
الآن ترسل `lines_input` مع الدورة: سطر لكل موظف بمبلغه، ويبقى المسار
القديم (نطاق + قيمة) كما هو فتُولّد السطور عند الاعتماد.

المرفوض: موظف مكرر في السطور (وإلا صُرف له ضعف المكافأة)، ومبلغ غير موجب،
وموظف من شركة أخرى، وتعديل سطور دورة معتمدة.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from hr.models import BonusLine, BonusRun, PayrollComponent
from hr.tests import make_company, make_user
from hr.tests_branch_scope import make_employee


class BonusLinesInputTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        self.user = make_user(self.company, self.branch, "hr_bonus_input", "hr", self.roles)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.emp = make_employee(self.company, self.branch, "E200")
        self.emp2 = make_employee(self.company, self.branch, "E201")
        self.component = PayrollComponent.objects.create(
            company=self.company,
            code="BONUS3",
            name_ar="مكافأة",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.MANUAL,
        )

    def _create(self, lines=None, **extra):
        payload = {
            "title": "مكافآت بمبالغ",
            "component": self.component.pk,
            "scope": "list",
            "employees": [],
            "calculation": "fixed",
            "value": "0",
        }
        payload.update(extra)
        if lines is not None:
            payload["lines_input"] = lines
        return self.client.post("/api/hr/bonus-runs/", payload, format="json")

    def test_lines_with_amounts_are_created_with_the_run(self):
        resp = self._create(
            [
                {"employee": self.emp.pk, "amount": "500"},
                {"employee": self.emp2.pk, "amount": "750"},
            ]
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        lines = {line.employee_id: line.amount for line in BonusLine.objects.filter(run_id=resp.data["id"])}
        self.assertEqual(lines, {self.emp.pk: Decimal("500"), self.emp2.pk: Decimal("750")})

    def test_duplicate_employee_in_lines_is_refused(self):
        resp = self._create(
            [
                {"employee": self.emp.pk, "amount": "500"},
                {"employee": self.emp.pk, "amount": "600"},
            ]
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مكرر", str(resp.data))
        self.assertFalse(BonusRun.objects.exists())

    def test_zero_amount_is_refused(self):
        resp = self._create([{"employee": self.emp.pk, "amount": "0"}])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("أكبر من صفر", str(resp.data))

    def test_legacy_path_without_lines_still_works(self):
        resp = self._create()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(BonusLine.objects.filter(run_id=resp.data["id"]).count(), 0)
