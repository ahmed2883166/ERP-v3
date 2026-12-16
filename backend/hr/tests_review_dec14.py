"""مراجعة 14/12/2026 — نطاق دورة المرتبات وجداول الضرائب العامة.

1) مستخدم مقيّد بفرع كان يرى دورة مرتبات الشركة كلها ويشغّلها (احتساب/
   اعتماد/ترحيل/صرف). الدورة نفسها بلا فرع وتُرحَّل لكل فروع الشركة
   قيودًا منفصلة، فتشغيلها من مستخدم فرع يُرحّل مرتبات الفروع الأخرى
   إلى الدفتر ويصرفها من خزينته. الآن: تُرى في القائمة كما هو مقصود،
   وتُشغَّل بصلاحية كل الفروع فقط.
2) إصدار الجدول الضريبي عام على كل الشركات، وكان مستخدم شركة واحدة
   يحذفه (أو يضيف إصدارًا) فيمسّ احتساب مرتبات شركات أخرى.
"""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from hr.models import PayrollCycle, TaxTableVersion
from hr.services import seed_egypt_tax_table
from hr.tests import HrTestBase, make_company
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role

HR_BRANCH_PERMISSIONS = [
    ("hr", "view"),
    # شاشة المرتبات صلاحية مستقلة (قرار 16/12): مستخدم موارد بشرية في فرع
    # يرى دورات شركته يحتاجها صراحةً.
    ("hr", "view_payroll"),
    ("hr", "create"),
    ("hr", "edit"),
    ("hr", "post"),
    ("hr", "approve"),
    ("hr", "reverse"),
]


def _make_role(company, code, name_ar, pairs):
    role = Role.objects.create(company=company, code=code, name_ar=name_ar)
    for module_code, action in pairs:
        RolePermission.objects.create(
            role=role,
            permission=Permission.objects.get(module__code=module_code, action=action),
        )
    return role


class PayrollCycleBranchScopeTests(HrTestBase):
    def setUp(self):
        super().setUp()
        role = _make_role(self.company, "hr_branch", "موارد بشرية — فرع", HR_BRANCH_PERMISSIONS)
        self.branch_user = User.objects.create_user(
            username="hr-branch",
            password="pass12345",
            role=User.Role.HR,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.branch_user, role, self.company, self.branch)
        self.branch_client = APIClient()
        self.branch_client.force_authenticate(user=self.branch_user)

    def test_branch_user_cannot_run_company_payroll_cycle(self):
        self._employee()
        cycle_id = self._cycle()
        # يراها: القائمة تعرض الدورات غير المرحّلة لكل الفروع (مقصود).
        resp = self.branch_client.get(f"/api/hr/payroll-cycles/{cycle_id}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        for action_name in (
            "calculate",
            "send_to_review",
            "approve",
            "post",
            "pay",
            "reverse_posting",
            "reverse_payment",
        ):
            resp = self.branch_client.post(
                f"/api/hr/payroll-cycles/{cycle_id}/{action_name}/",
                {"treasury_account": self.cash.pk},
                format="json",
            )
            self.assertEqual(resp.status_code, 403, (action_name, resp.content))
        self.assertEqual(PayrollCycle.objects.get(pk=cycle_id).status, PayrollCycle.Status.DRAFT)

    def test_company_wide_user_still_runs_the_cycle(self):
        self._employee()
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        self.assertEqual(PayrollCycle.objects.get(pk=cycle_id).status, PayrollCycle.Status.CALCULATED)


class GlobalTaxTableGuardTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        seed_egypt_tax_table()
        self.client = APIClient()
        # مدير الشركة: كل الصلاحيات، ومنها hr:delete — ومع ذلك لا يمسّ جدولًا عامًا.
        self.client.force_authenticate(user=self.user)

    def test_company_admin_cannot_delete_global_tax_version(self):
        version = TaxTableVersion.objects.filter(tax_table__code="EG_INCOME_TAX").first()
        self.assertIsNotNone(version)
        resp = self.client.delete(f"/api/hr/tax-table-versions/{version.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(TaxTableVersion.objects.filter(pk=version.pk).exists())

    def test_company_admin_cannot_add_global_tax_version(self):
        # نغلق الإصدار الساري أولًا حتى لا يتداخل الجديد معه (تداخل الإصدارات
        # يُرفض في النموذج بـ400 قبل الوصول إلى حارس الصلاحية).
        current = TaxTableVersion.objects.filter(tax_table__code="EG_INCOME_TAX", valid_to__isnull=True).first()
        current.valid_to = datetime.date(2029, 12, 31)
        current.save(update_fields=["valid_to"])
        table = current.tax_table
        resp = self.client.post(
            "/api/hr/tax-table-versions/",
            {
                "tax_table": table.pk,
                "valid_from": "2030-01-01",
                "annual_personal_exemption": "20000",
                "bracket_groups": [{"income_max": None, "brackets": [{"up_to": None, "rate": "10"}]}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(TaxTableVersion.objects.filter(valid_from="2030-01-01").exists())
