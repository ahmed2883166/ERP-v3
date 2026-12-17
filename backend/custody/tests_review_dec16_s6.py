"""مراجعة 16 ديسمبر — القسم 6، البند 15 (87): سطر تسوية العهدة يحمل مركز
تكلفة اختياريًا يصل إلى قيد المصروف (كانت مراكز التكلفة لا تغذيها إلا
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
from treasury.models import TreasuryTransaction
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


class CustodySettlementCostCenterTests(TestCase):
    def setUp(self):
        from hr.models import Employee
        import datetime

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
        self.employee = Employee.objects.create(
            company=self.company,
            code="E-CC",
            full_name_ar="موظف عهدة",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("8000"),
            currency=self.company.currency,
        )
        self.cost_center = CostCenter.objects.create(company=self.company, code="CC-C", name="عمليات")
        # العهدة عبر خدمتها الرسمية: تحتاج خزينة وترحّل 1160.
        from treasury.models import TreasuryAccount
        from treasury.services import post_treasury_transaction
        from custody.services import issue_custody

        self.treasury = treasury = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("50000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=treasury,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("50000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل",
        )
        self.custody = issue_custody(
            company=self.company,
            employee=self.employee,
            amount=Decimal("1000"),
            purpose="مهمة",
            treasury_account=treasury,
            issue_date=datetime.date(2026, 1, 5),
            branch=self.branch,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _settle(self, **extra):
        line = {
            "expense_account": get_account(self.company, "6000").pk,
            "amount": "400",
            "receipt_ref": "RC-1",
        }
        line.update(extra)
        return self.client.post(
            f"/api/custody/custodies/{self.custody.pk}/settle/",
            {
                "lines": [line],
                "returned_amount": "600",
                "treasury_account": self.treasury.pk,
            },
            format="json",
        )

    def test_cost_center_reaches_the_settlement_expense_line(self):
        resp = self._settle(cost_center=self.cost_center.pk)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.custody.refresh_from_db()
        settlement = self.custody.settlements.first()
        self.assertEqual(settlement.lines.first().cost_center_id, self.cost_center.pk)
        lines = effective_journal_lines(self.company).filter(entry=settlement.expense_journal)
        tagged = [line for line in lines if line.cost_center_id == self.cost_center.pk]
        self.assertEqual(len(tagged), 1)
        self.assertEqual(tagged[0].debit, Decimal("400.00"))

    def test_settlement_without_cost_center_posts_normally(self):
        # قاعدة بند ٨٧ (المرحلة ١): المركز صار مطلوبًا إذا كانت الشركة تعمل
        # بمراكز نشطة والحساب تحليلي. فهذا السيناريو صار يعني «شركة لا تعمل
        # بمراكز» — نُعطّل المركز بدل تغيير التوقّع. الحارس نفسه لم يُخفَّف.
        CostCenter.objects.filter(pk=self.cost_center.pk).update(is_active=False)
        resp = self._settle()
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement = self.custody.settlements.first()
        self.assertIsNone(settlement.lines.first().cost_center_id)
