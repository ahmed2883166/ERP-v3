"""مانع إقفال ناقص: مرتجعات المواد وإتلافاتها وتكاليف الموارد المسودة.

الإقفال كان يفحص المستخلصات والشهادات وصرفيات المواد المسودة فقط. ترحيل
مرتجع/إتلاف/تكلفة مورد بعد الإقفال يقيّد تكلفة (6300) أو يعيد مخزونًا في سنة
مقفلة، فيتغيّر ربح سنة أُغلقت أرقامها.
"""

import datetime
from decimal import Decimal as D

from django.test import TestCase

from accounting.closing import pre_close_check
from core.services import create_fiscal_year
from retail.models import Product
from warehouses.models import Warehouse

from .models import MaterialIssue, MaterialIssueReturn, MaterialLoss, Project, ProjectResourceCost
from .tests import make_company

YEAR = 2026


class ClosingDraftContractingDocumentsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.fiscal_year = create_fiscal_year(self.company, YEAR)
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="WH1", name="المخزن الرئيسي"
        )
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع")
        self.product = Product.objects.create(
            company=self.company, name="أسمنت", sku="CEM", purchase_price=D("50"), sale_price=D("100")
        )
        self.issue = MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=self.product,
            quantity=D("10"),
            issue_date=datetime.date(YEAR, 3, 1),
            number="MI-1",
            status=MaterialIssue.Status.POSTED,
            total_cost=D("500"),
        )

    def _cash(self):
        from accounting.services import get_account
        from treasury.models import TreasuryAccount

        return TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=D("50000"),
        )

    def _kinds(self):
        return {blocker["kind"] for blocker in pre_close_check(self.company, self.fiscal_year)}

    def test_draft_material_return_blocks_closing(self):
        MaterialIssueReturn.objects.create(
            company=self.company,
            material_issue=self.issue,
            branch=self.branch,
            warehouse=self.warehouse,
            product=self.product,
            quantity=D("1"),
            return_date=datetime.date(YEAR, 6, 1),
            number="MR-1",
            status=MaterialIssueReturn.Status.DRAFT,
            total_cost=D("50"),
        )
        self.assertIn("material_issue_returns", self._kinds())

    def test_draft_material_loss_blocks_closing(self):
        MaterialLoss.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=self.product,
            quantity=D("1"),
            loss_date=datetime.date(YEAR, 6, 2),
            number="ML-1",
            status=MaterialLoss.Status.DRAFT,
            total_cost=D("50"),
            reason=MaterialLoss.Reason.DAMAGE,
        )
        self.assertIn("material_losses", self._kinds())

    def test_draft_project_resource_cost_blocks_closing(self):
        ProjectResourceCost.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            kind=ProjectResourceCost.Kind.LABOR,
            description="نجار",
            hours=D("8"),
            rate=D("50"),
            cost_date=datetime.date(YEAR, 6, 3),
            treasury_account=self._cash(),
            number="PRC-1",
            status=ProjectResourceCost.Status.DRAFT,
        )
        self.assertIn("project_resource_costs", self._kinds())
