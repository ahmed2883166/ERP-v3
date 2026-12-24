"""M-023 — صرفية مواد لصنف متتبع بالتشغيلة تُخرج من مخزنها لا من غيره.

كان مسار التشغيلة في `post_material_issue` يفحص رصيد المخزن المحدد على
المستند ثم يستدعي `consume_stock_detail` بلا مخزن، فتستهلك الطبقات من
أي مخزن في الفرع: ينقص مخزن آخر ويبقى المخزن المحدد على رصيده، والمستند
يقول إن الصرف منه. الإصلاح يمرّر مخزن الصرف في المسارين.

كذلك مخزن الصرف على صرفية مرحّلة: تغييره بعد الترحيل يجعل المستند يخالف
حركة المخزون التي وقعت فعلًا، فيُقفل مثل بقية حقول المستند المرحّل.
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
from retail.models import Product, ProductBatch, Stock
from warehouses.models import Warehouse

from .models import Contract, MaterialIssue, Project
from .serializers import MaterialIssueSerializer
from .services import post_material_issue


class MaterialIssueBatchWarehouseTests(TestCase):
    def setUp(self):
        company = create_company_with_setup(name="شركة صرفية تشغيلة بمخزن")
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
            company=company, branch=branch, code="BW1", name="الافتراضي", is_default=True
        )
        self.w2 = Warehouse.objects.create(company=company, branch=branch, code="BW2", name="الثاني")
        self.product = Product.objects.create(
            company=company,
            name="أسمنت",
            sku="MI-BATCH-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.BATCH,
        )
        # تشغيلتان: واحدة في كل مخزن. الأقدم في w1، فلا بد أن يُصرف من
        # تشغيلة w2 وحدها حين يُحدَّد w2.
        self.batch_w1 = ProductBatch.objects.create(
            company=company,
            branch=branch,
            product=self.product,
            batch_number="B-W1",
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
        )
        self.batch_w2 = ProductBatch.objects.create(
            company=company,
            branch=branch,
            product=self.product,
            batch_number="B-W2",
            quantity=Decimal("10"),
            unit_cost=Decimal("120"),
        )
        receive_stock(
            company=company,
            branch=branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="mi-batch-w1",
            warehouse=self.w1,
            batch=self.batch_w1,
        )
        receive_stock(
            company=company,
            branch=branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("120"),
            source_type="test",
            source_id="mi-batch-w2",
            warehouse=self.w2,
            batch=self.batch_w2,
        )

    def _quantity(self, warehouse):
        row = Stock.objects.filter(branch=self.branch, warehouse=warehouse, product=self.product).first()
        return row.quantity if row is not None else Decimal("0")

    def _issue(self, quantity, warehouse):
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

    def test_batch_issue_takes_cost_layers_from_the_chosen_warehouse_only(self):
        issue = self._issue("5", self.w2)

        self.assertEqual(issue.status, MaterialIssue.Status.POSTED)
        # المخزن المحدد وحده ينقص، والمخزن الآخر يبقى على رصيده.
        self.assertEqual(self._quantity(self.w2), Decimal("5.000"))
        self.assertEqual(self._quantity(self.w1), Decimal("10.000"))
        # التكلفة من طبقة w2 (120) لا من طبقة w1 (100) — لو سُحبت طبقة
        # المخزن الآخر لظهرت التكلفة 500 بدل 600.
        self.assertEqual(issue.total_cost, Decimal("600.00"))

    def test_posted_issue_warehouse_cannot_be_changed(self):
        issue = self._issue("5", self.w2)

        serializer = MaterialIssueSerializer(
            instance=issue,
            data={"warehouse": self.w1.pk},
            partial=True,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("warehouse", serializer.errors)

        issue.refresh_from_db()
        self.assertEqual(issue.warehouse_id, self.w2.pk)
