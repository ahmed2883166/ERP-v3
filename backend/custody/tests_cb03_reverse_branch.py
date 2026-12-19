"""CB-03: عكس تسوية/صرف عهدة لا يمرّ على حساب خزينة فرع آخر.

الإصلاح (fixes36) قيّد مساري الصرف والتسوية، وبقي مسارا العكس:
مستخدم محدود بفرع كان يعكس تسوية عهدة (أو صرفها) على حساب خزينة فرع
آخر، فيتحرك النقد على حساب خارج نطاقه بصلاحية عكس فقط.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.services import get_account
from core.services import create_fiscal_year
from core.models import Branch, User
from hr.models import Employee
from modules.tests import make_company
from permissions.models import Permission, Role
from permissions.services import assign_role
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

from .services import issue_custody, settle_custody


@override_settings(TEST_TODAY=datetime.date(2027, 3, 1))
class ReverseBranchScopeTests(TestCase):
    def setUp(self):
        self.company, self.admin = make_company()
        # الساعة مثبتة على 2027-03-01، فعكس التسوية يُؤرَّخ في سنة 2027 لا سنة اليوم الحقيقي.
        create_fiscal_year(self.company, 2027)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ب")
        self.today = datetime.date.today()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق الفرع أ",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
            current_balance=Decimal("10000"),
        )
        self.other_cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق الفرع ب",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.other_branch,
            current_balance=Decimal("10000"),
        )
        for account, label in ((self.cash, "أ"), (self.other_cash, "ب")):
            post_treasury_transaction(
                company=self.company,
                treasury_account=account,
                kind="RECEIPT",
                amount=Decimal("10000"),
                transaction_date=self.today,
                description=f"تمويل صندوق الفرع {label}",
                created_by=self.admin,
            )
        self.other_employee = Employee.objects.create(
            company=self.company,
            code="E-CB3-B",
            full_name_ar="موظف الفرع ب",
            branch=self.other_branch,
            hire_date=self.today,
            basic_salary=Decimal("1000"),
            currency=self.company.currency,
        )
        self.employee = Employee.objects.create(
            company=self.company,
            code="E-CB3",
            full_name_ar="موظف اختبار",
            branch=self.branch,
            hire_date=self.today,
            basic_salary=Decimal("1000"),
            currency=self.company.currency,
        )
        self.branch_user = User.objects.create_user(
            username="branch_custody",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        role = Role.objects.create(company=self.company, code="cb03_custody", name_ar="عكس العهد")
        for action in ("view", "reverse", "post", "create"):
            role.role_permissions.create(permission=Permission.objects.get(module__code="custody", action=action))
        assign_role(self.branch_user, role, self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.branch_user)

    def _custody(self, treasury_account, employee=None):
        return issue_custody(
            company=self.company,
            employee=employee or self.employee,
            amount=Decimal("500"),
            purpose="عهدة اختبار",
            treasury_account=treasury_account,
            issue_date=self.today,
            created_by=self.admin,
        )

    def _settlement(self, treasury_account, employee=None):
        custody = self._custody(treasury_account, employee)
        return settle_custody(
            custody,
            lines=[],
            returned_amount=Decimal("500"),
            treasury_account=treasury_account,
            settlement_date=self.today,
            created_by=self.admin,
        )

    def _move_other_employee_to_branch(self):
        """نقل موظف الفرع ب إلى الفرع أ بعد الصرف: العهدة تصبح مرئية
        لمستخدم الفرع أ بينما حساب خزينتها ما زال في الفرع ب."""
        self.other_employee.branch = self.branch
        self.other_employee.save(update_fields=["branch"])

    def test_branch_user_cannot_reverse_other_branch_settlement(self):
        settlement = self._settlement(self.other_cash, self.other_employee)
        self._move_other_employee_to_branch()
        before = TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance

        res = self.client.post(f"/api/custody/settlements/{settlement.pk}/reverse/", {}, format="json")

        self.assertEqual(res.status_code, 400)
        self.assertIn("فرع آخر", str(res.data))
        self.assertEqual(TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance, before)

    def test_branch_user_cannot_reverse_other_branch_issue(self):
        custody = self._custody(self.other_cash, self.other_employee)
        self._move_other_employee_to_branch()
        before = TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance

        res = self.client.post(f"/api/custody/custodies/{custody.pk}/reverse_issue/", {}, format="json")

        self.assertEqual(res.status_code, 400)
        self.assertIn("فرع آخر", str(res.data))
        self.assertEqual(TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance, before)

    def test_branch_user_can_reverse_own_branch_settlement(self):
        settlement = self._settlement(self.cash)

        res = self.client.post(f"/api/custody/settlements/{settlement.pk}/reverse/", {}, format="json")

        self.assertEqual(res.status_code, 200)
