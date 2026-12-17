"""مراجعة 16 ديسمبر — القسم 6، البند 15 (87): مصروف النثريات يحمل مركز
تكلفة اختياريًا يُمرَّر لقيد المصروف (كانت مراكز التكلفة لا تصلها إلا
القيود اليدوية).
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account, seed_default_chart
from cost_centers.models import CostCenter
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from petty_cash.models import PettyCashExpense


class PettyCashCostCenterTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        create_fiscal_year(self.company, 2026)
        self.admin = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.admin, roles["admin"], self.company, self.branch)
        # الصندوق عبر خدمته الرسمية: يمرّ بتمويل خزينة ويرحّل 1020.
        from hr.models import Employee
        from treasury.models import TreasuryAccount
        from treasury.services import post_treasury_transaction

        custodian = Employee.objects.create(
            company=self.company,
            code="E1",
            full_name_ar="أمين الصندوق",
            branch=self.branch,
            hire_date=__import__("datetime").date(2026, 1, 1),
            basic_salary=Decimal("5000"),
            currency=self.company.currency,
        )
        treasury = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق رئيسي",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=treasury,
            kind=__import__("treasury.models", fromlist=["TreasuryTransaction"]).TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=__import__("datetime").date(2026, 1, 1),
            description="تمويل",
        )
        from petty_cash.services import create_fund

        self.fund = create_fund(
            company=self.company,
            name="نثريات",
            code="PC1",
            custodian=custodian,
            approved_amount=Decimal("5000"),
            initial_funding_amount=Decimal("5000"),
            funding_treasury_account=treasury,
            branch=self.branch,
        )
        self.cost_center = CostCenter.objects.create(company=self.company, code="CC2", name="تشغيل")
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _expense(self, **extra):
        payload = {
            "expense_account": get_account(self.company, "6000").pk,
            "amount": "300",
            "description": "أدوات نظافة",
            "receipt_ref": "R-1",
        }
        payload.update(extra)
        return self.client.post(f"/api/petty_cash/funds/{self.fund.pk}/expense/", payload, format="json")

    def test_cost_center_reaches_the_expense_journal_line(self):
        resp = self._expense(cost_center=self.cost_center.pk)
        self.assertEqual(resp.status_code, 201, resp.content)
        expense = PettyCashExpense.objects.get(pk=resp.data["id"])
        self.assertEqual(expense.cost_center_id, self.cost_center.pk)
        lines = effective_journal_lines(self.company).filter(entry=expense.journal)
        tagged = [line for line in lines if line.cost_center_id == self.cost_center.pk]
        self.assertEqual(len(tagged), 1)
        self.assertEqual(tagged[0].debit, Decimal("300.00"))

    def test_expense_without_cost_center_posts_normally(self):
        resp = self._expense(receipt_ref="R-2")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIsNone(PettyCashExpense.objects.get(pk=resp.data["id"]).cost_center_id)

    def test_cost_center_of_another_company_is_refused(self):
        other = create_company_with_setup(name=unique_company_name())
        foreign = CostCenter.objects.create(company=other, code="Y", name="غريب")
        resp = self._expense(receipt_ref="R-3", cost_center=foreign.pk)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(PettyCashExpense.objects.filter(company=self.company).exists())
