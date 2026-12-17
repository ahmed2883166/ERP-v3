"""fixes29 — دفعة الرواتب: نطاق فرع حساب الخزينة عند الصرف، وقفل رصيد
التزام المرتبات، وحارس على نتيجة المرتبات بعد الترحيل/الصرف."""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError

from accounting.services import get_account
from core.models import Branch, User
from hr.models import PayrollCycle, PayrollResult
from hr.tests import HrTestBase
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def _branch_limited_user(test, username, branch):
    """دور بصلاحيات hr فقط — بلا core:branch_all، فالمستخدم محدود بفرعه."""
    role = Role.objects.create(company=test.company, code=f"hr_{username}", name_ar=username)
    for permission in Permission.objects.filter(module__code="hr"):
        RolePermission.objects.create(role=role, permission=permission)
    user = User.objects.create_user(
        username=username, password="x", role=User.Role.HR, company=test.company, branch=branch
    )
    assign_role(user, role, test.company, branch)
    return user


class PayrollPayBranchScopeTests(HrTestBase):
    def test_pay_refuses_treasury_account_of_another_branch(self):
        self._employee(code="E001", basic="30000")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        other_cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق الفرع الثاني",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=other_branch,
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=other_cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("200000"),
            transaction_date=datetime.date(2025, 1, 1),
            description="تمويل فرع آخر",
        )
        limited = _branch_limited_user(self, "limited", self.branch)
        self.client.force_authenticate(user=limited)
        resp = self.client.post(
            f"/api/hr/payroll-cycles/{cycle_id}/pay/",
            {
                "treasury_account": other_cash.pk,
                "payment_date": str(PayrollCycle.objects.get(pk=cycle_id).payment_date),
            },
            format="json",
        )
        # الصرف مرفوض: مستخدم محدود بفرع لا يشغّل دورة الشركة أصلًا (403)،
        # وحتى لو مرّ فالخدمة ترفض حساب خزينة فرع آخر — ولا حركة على الخزينة.
        self.assertEqual(resp.status_code, 403, resp.content)
        other_cash.refresh_from_db()
        self.assertEqual(other_cash.current_balance, Decimal("200000"))


class PayrollResultLockTests(HrTestBase):
    def test_posted_cycle_result_cannot_be_edited(self):
        self._employee(code="E001", basic="30000")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "posted")
        result = PayrollResult.objects.filter(cycle_id=cycle_id).first()
        result.net_pay = result.net_pay + Decimal("1000")
        with self.assertRaises(DjangoValidationError):
            result.save()
        line = result.lines.first()
        line.amount = line.amount + Decimal("1")
        with self.assertRaises(DjangoValidationError):
            line.save()

    def test_draft_cycle_result_still_editable(self):
        self._employee(code="E001", basic="30000")
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        result = PayrollResult.objects.filter(cycle_id=cycle_id).first()
        result.net_pay = result.net_pay + Decimal("1")
        result.save()
        self.assertTrue(PayrollResult.objects.filter(pk=result.pk).exists())
