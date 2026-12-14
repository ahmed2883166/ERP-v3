"""سطور المكافآت: تُضاف وتُعدَّل في مسودة الدورة فقط.

الدورة تولّد السطور من نطاقها عند الاعتماد، لكن الخادم يسمح أيضًا بإدخال
سطر يدوي لمبلغ مختلف لموظف — بلا واجهة كانت الطريقة الوحيدة هي قيمة موحّدة
لكل الدورة. الشاشة الآن تضيف/تعدّل/تحذف السطر، والخادم يرفض أي تعديل بعد
الاعتماد (السطر باب دخول المكافأة إلى دورة المرتبات).
"""

from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from hr.models import BonusLine, BonusRun, PayrollComponent
from hr.tests import make_company, make_user
from hr.tests_branch_scope import make_employee


class BonusLinesApiTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        self.user = make_user(self.company, self.branch, "hr_bonus_lines", "hr", self.roles)
        self.approver = make_user(self.company, self.branch, "bonus_approver2", "admin", self.roles)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.approver_client = APIClient()
        self.approver_client.force_authenticate(user=self.approver)
        self.emp = make_employee(self.company, self.branch, "E100")
        self.emp2 = make_employee(self.company, self.branch, "E101")
        self.component = PayrollComponent.objects.create(
            company=self.company,
            code="BONUS2",
            name_ar="مكافأة",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.MANUAL,
        )
        resp = self.client.post(
            "/api/hr/bonus-runs/",
            {
                "title": "دورة مكافآت",
                "component": self.component.pk,
                "scope": "list",
                "employees": [],
                "calculation": "fixed",
                "value": "0",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.run_id = resp.data["id"]

    def _add_line(self, employee, amount):
        return self.client.post(
            "/api/hr/bonus-lines/",
            {"run": self.run_id, "employee": employee.pk, "amount": amount},
            format="json",
        )

    def test_manual_line_can_be_added_to_a_draft_run(self):
        resp = self._add_line(self.emp, "500")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(BonusLine.objects.filter(run_id=self.run_id).count(), 1)
        run = BonusRun.objects.get(pk=self.run_id)
        self.assertEqual(run.lines.aggregate(total=Sum("amount"))["total"], Decimal("500"))

    def test_line_amount_can_be_edited_in_draft(self):
        line_id = self._add_line(self.emp, "500").data["id"]
        resp = self.client.patch(f"/api/hr/bonus-lines/{line_id}/", {"amount": "750"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(BonusLine.objects.get(pk=line_id).amount, Decimal("750"))

    def test_line_can_be_deleted_in_draft(self):
        # الحذف صلاحية hr:delete وحدها (مستخدم hr هنا بلا حذف) — يُنفَّذ بمدير.
        line_id = self._add_line(self.emp, "500").data["id"]
        resp = self.approver_client.delete(f"/api/hr/bonus-lines/{line_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(BonusLine.objects.filter(pk=line_id).exists())

    def test_edit_after_approval_is_refused(self):
        self._add_line(self.emp, "500")
        self._add_line(self.emp2, "500")
        resp = self.approver_client.post(f"/api/hr/bonus-runs/{self.run_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        line = BonusLine.objects.filter(run_id=self.run_id).first()
        resp = self.client.patch(f"/api/hr/bonus-lines/{line.pk}/", {"amount": "1"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
