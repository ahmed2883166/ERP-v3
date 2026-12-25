"""بند وكيل C — مخزن الصرف على صرفية مواد المشروع (قرار ١٨/١٢/٢٠٢٦).

بلا تحديد يُصرف من المخزن الافتراضي (السلوك القائم). بتحديد مخزن يخرج
الصنف وتكلفته من هذا المخزن وحده، ويُرفض الترحيل إن لم يكفِ رصيده —
برسالة تسمّي المخزن، بلا سحب صامت من مخزن آخر.
"""

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, Stock
from warehouses.models import Warehouse

from .models import Contract, MaterialIssue, Project
from .services import post_material_issue


class MaterialIssueWarehouseTests(TestCase):
    def setUp(self):
        company = create_company_with_setup(name="شركة صرفية بمخزن")
        seed_default_chart(company)
        activate_core_modules(company)
        activate_activity(company, "contracting")
        activate_activity(company, "retail")
        branch = company.branches.filter(is_main=True).first()
        user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=company, branch=branch
        )
        self.company, self.branch, self.user = company, branch, user
        customer = create_customer_with_opening(company=company, name="عميل", opening_balance=0)
        self.project = Project.objects.create(
            company=company, branch=branch, name="مشروع", client=customer, status=Project.Status.ACTIVE
        )
        Contract.objects.create(
            company=company,
            project=self.project,
            number="C-1",
            title="عقد",
            amount=Decimal("100000"),
            status=Contract.Status.ACTIVE,
        )
        self.w1 = Warehouse.objects.create(
            company=company, branch=branch, code="MW1", name="الافتراضي", is_default=True
        )
        self.w2 = Warehouse.objects.create(company=company, branch=branch, code="MW2", name="الثاني")
        self.product = Product.objects.create(
            company=company,
            name="حديد",
            sku="MI-WH-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        receive_stock(
            company=company,
            branch=branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="mi-wh-recv-w1",
            warehouse=self.w1,
        )

    def _issue(self, quantity="4", warehouse=None):
        issue = MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=self.product,
            warehouse=warehouse,
            quantity=Decimal(quantity),
            issue_date=timezone.localdate(),
        )
        return post_material_issue(issue.pk, company=self.company, actor=self.user)

    def _quantity(self, warehouse):
        row = Stock.objects.filter(branch=self.branch, warehouse=warehouse, product=self.product).first()
        return row.quantity if row is not None else Decimal("0")

    def test_issue_without_warehouse_uses_the_default(self):
        self._issue("4")

        self.assertEqual(self._quantity(self.w1), Decimal("6.000"))
        self.assertEqual(self._quantity(self.w2), Decimal("0.000"))

    def test_issue_with_insufficient_warehouse_stock_is_rejected_naming_it(self):
        issue = MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=self.product,
            warehouse=self.w2,
            quantity=Decimal("4"),
            issue_date=timezone.localdate(),
        )

        with self.assertRaisesMessage(ValueError, "MW2"):
            post_material_issue(issue.pk, company=self.company, actor=self.user)

        issue.refresh_from_db()
        self.assertEqual(issue.status, MaterialIssue.Status.DRAFT)
        self.assertIsNone(issue.journal_entry_id)
        self.assertEqual(self._quantity(self.w1), Decimal("10.000"))

    def test_issue_from_a_warehouse_with_stock_consumes_it(self):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("110"),
            source_type="test",
            source_id="mi-wh-recv-w2",
            warehouse=self.w2,
        )

        self._issue("5", warehouse=self.w2)

        self.assertEqual(self._quantity(self.w1), Decimal("10.000"))
        self.assertEqual(self._quantity(self.w2), Decimal("0.000"))
