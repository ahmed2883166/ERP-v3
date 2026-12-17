"""تقرير تكلفة المشروع ينقص مرتجع المواد: الدفتر 600 لا 1,000.

مرتجع صرفية المواد يعيد الشرائح للمخزن بقيد مدين 1200 / دائن 6300، فتكلفة
المشروع في الدفتر تنقص بقيمته. التقرير كان يجمع صرفيات المواد المرحّلة
وحدها، فيُظهر تكلفة أعلى من الدفتر بالفرق نفسه.
"""

import datetime
from decimal import Decimal

from contracting.models import MaterialIssue
from contracting.services import (
    create_material_issue_return,
    post_material_issue,
    post_material_issue_return,
    project_cost_report,
)
from retail.models import Product
from warehouses.models import Warehouse

from .tests_dec14_batch4 import MaterialIssueTrackedStockTests


class ProjectCostMaterialReturnsTests(MaterialIssueTrackedStockTests):
    def _warehouse(self):
        warehouse = Warehouse.objects.filter(company=self.company).first()
        if warehouse is None:
            warehouse = Warehouse.objects.create(company=self.company, branch=self.branch, name="المخزن الرئيسي")
        return warehouse

    def test_material_return_reduces_project_materials_cost(self):
        product = Product.objects.create(
            company=self.company,
            name="أسمنت",
            sku="CEM-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )
        from retail.costing import receive_stock

        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="recv-cem",
        )
        issue = MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=product,
            quantity=Decimal("10"),
            issue_date=datetime.date.today(),
        )
        post_material_issue(issue.pk, company=self.company, actor=self.user)
        issue.refresh_from_db()
        self.assertEqual(issue.total_cost, Decimal("1000.00"))

        draft = create_material_issue_return(
            company=self.company,
            material_issue=issue,
            quantity=Decimal("4"),
            warehouse=self._warehouse(),
            return_date=datetime.date.today(),
            user=self.user,
        )
        post_material_issue_return(draft.pk, company=self.company, actor=self.user)
        draft.refresh_from_db()
        self.assertEqual(draft.total_cost, Decimal("400.00"))

        report = project_cost_report(self.project)
        self.assertEqual(Decimal(report["materials_cost"]), Decimal("600.00"))
        self.assertEqual(Decimal(report["total_cost"]), Decimal("600.00"))
