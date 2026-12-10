"""CB-03: عكس تسوية صندوق نثريات لا يمرّ على حساب خزينة فرع آخر.

الإصلاح (fixes36) قيّد إنشاء الصندوق وتسويته وإغلاقه، وبقي مسار
العكس: مستخدم محدود بفرع كان يعكس تسوية صندوق على حساب خزينة فرع
آخر، فيُعاد المبلغ على حساب خارج نطاقه بصلاحية عكس فقط.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from core.models import Branch, User
from hr.models import Employee
from modules.tests import make_company
from permissions.models import Permission, Role
from permissions.services import assign_role
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

from .services import add_expense, create_fund, settle_fund


class ReverseBranchScopeTests(TestCase):
    def setUp(self):
        self.company, self.admin = make_company()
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
            code="E-CB3-PC-B",
            full_name_ar="أمين الفرع ب",
            branch=self.other_branch,
            hire_date=self.today,
            basic_salary=Decimal("1000"),
            currency=self.company.currency,
        )
        self.employee = Employee.objects.create(
            company=self.company,
            code="E-CB3-PC",
            full_name_ar="أمين صندوق",
            branch=self.branch,
            hire_date=self.today,
            basic_salary=Decimal("1000"),
            currency=self.company.currency,
        )
        self.branch_user = User.objects.create_user(
            username="branch_petty",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        role = Role.objects.create(company=self.company, code="cb03_petty", name_ar="عكس النثريات")
        for action in ("view", "reverse", "post", "create"):
            role.role_permissions.create(permission=Permission.objects.get(module__code="petty_cash", action=action))
        assign_role(self.branch_user, role, self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.branch_user)

    def _settlement(self, treasury_account, code, custodian=None):
        fund = create_fund(
            company=self.company,
            name=f"صندوق {code}",
            code=code,
            custodian=custodian or self.employee,
            approved_amount=Decimal("1000"),
            initial_funding_amount=Decimal("500"),
            funding_treasury_account=treasury_account,
            funding_date=self.today,
            created_by=self.admin,
        )
        add_expense(
            fund,
            expense_account=get_account(self.company, "5100"),
            amount=Decimal("100"),
            description="مصروف اختبار",
            receipt_ref="R-CB3",
            expense_date=self.today,
            created_by=self.admin,
        )
        return settle_fund(
            fund,
            replenishment_amount=Decimal("100"),
            treasury_account=treasury_account,
            settlement_date=self.today,
            created_by=self.admin,
        )

    def test_branch_user_cannot_reverse_other_branch_settlement(self):
        # التسوية فرعُها فرع حساب تمويل الصندوق (branch_field)،
        # فمستخدم الفرع أ لا يراها أصلًا: الرفض 404 من نطاق الفرع،
        # وحارس العكس يبقى ظهيرًا لو صار الحساب مرئيًا.
        settlement = self._settlement(self.other_cash, "PC-CB3-B", custodian=self.other_employee)
        before = TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance

        res = self.client.post(f"/api/petty_cash/settlements/{settlement.pk}/reverse/", {}, format="json")

        self.assertEqual(res.status_code, 404)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.other_cash.pk).current_balance, before)

    def test_branch_user_can_reverse_own_branch_settlement(self):
        settlement = self._settlement(self.cash, "PC-CB3-A")

        res = self.client.post(f"/api/petty_cash/settlements/{settlement.pk}/reverse/", {}, format="json")

        self.assertEqual(res.status_code, 200)
