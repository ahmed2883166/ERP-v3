"""تكلفة صرفية المواد لمشروع تُخصم من تشغيلة الصرف نفسها.

الفجوة: التكلفة كانت تُستهلك بلا قيد تشغيلة (FIFO بتاريخ الاستلام، بلا
استثناء المنتهي) بينما التشغيلة تُحسم بعدها بأقدم صلاحية وبلا منتهية.
فمع تشغيلة منتهية أقدم استلامًا، كانت الصرفية تخصم تكلفتها وتُسجّل
تشغيلة أخرى — تكلفة من طبقة تشغيلة غير المصروفة.
"""

from datetime import timedelta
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
from retail.tracking import receive_batch
from warehouses.models import Warehouse

from .models import Contract, MaterialIssue, Project
from .services import post_material_issue


class MaterialIssueCostFollowsBatchTests(TestCase):
    def setUp(self):
        company = create_company_with_setup(name="شركة تكلفة تشغيلة الصرف")
        seed_default_chart(company)
        activate_core_modules(company)
        activate_activity(company, "contracting")
        activate_activity(company, "retail")
        branch = company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=company, branch=branch
        )
        self.company, self.branch = company, branch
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
        self.warehouse = Warehouse.objects.create(
            company=company, branch=branch, code="BW1", name="مخزن الصرف", is_default=True
        )
        self.product = Product.objects.create(
            company=company,
            name="أسمنت",
            sku="MI-COST-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.BATCH,
        )
        today = timezone.localdate()
        # المنتهية أقدم استلامًا (100) وغير المنتهية أحدث (120): ترتيب
        # «تاريخ الاستلام» يخالف ترتيب «الصلاحية».
        self.expired = receive_batch(
            company=company,
            branch=branch,
            product=self.product,
            batch_number="B-EXPIRED",
            expiry_date=today - timedelta(days=1),
            quantity=Decimal("4"),
            unit_cost=Decimal("100"),
        )
        self.fresh = receive_batch(
            company=company,
            branch=branch,
            product=self.product,
            batch_number="B-FRESH",
            expiry_date=today + timedelta(days=300),
            quantity=Decimal("6"),
            unit_cost=Decimal("120"),
        )
        for batch in (self.expired, self.fresh):
            receive_stock(
                company=company,
                branch=branch,
                product=self.product,
                quantity=batch.quantity,
                unit_cost=batch.unit_cost,
                source_type="test",
                source_id=f"recv-{batch.pk}",
                warehouse=self.warehouse,
                batch=batch,
            )

    def _issue(self, quantity="4"):
        issue = MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=self.product,
            quantity=Decimal(quantity),
            issue_date=timezone.localdate(),
        )
        return post_material_issue(issue.pk, company=self.company, actor=self.user)

    def test_cost_comes_from_the_issued_batch_not_the_expired_one(self):
        issue = self._issue("4")
        # الصرف من التشغيلة غير المنتهية وحدها (4 × 120)، لا من المنتهية (4 × 100).
        self.assertEqual(issue.total_cost, Decimal("480.00"))
        self.assertEqual(
            [(row["batch_id"], Decimal(row["quantity"])) for row in issue.batch_breakdown],
            [(self.fresh.pk, Decimal("4"))],
        )
        for chunk in issue.layer_breakdown:
            self.assertEqual(chunk.get("batch_id"), self.fresh.pk)

    def test_expired_batch_is_neither_issued_nor_charged(self):
        issue = self._issue("4")
        self.expired.refresh_from_db()
        self.assertEqual(self.expired.quantity, Decimal("4.000"))
        # طبقة المنتهية لم تُستهلك: 4 وحدات ما زالت في طبقتها.
        remaining_layers = sum(
            Decimal(str(row.quantity)) for row in self.product.cost_layers.filter(batch=self.expired)
        )
        self.assertEqual(remaining_layers, Decimal("4"))
        self.assertEqual(issue.total_cost, Decimal("480.00"))
        # ورصيد المخزون الكلي ينقص بالكمية المصروفة وحدها.
        total_stock = sum(
            row.quantity for row in Stock.objects.filter(company=self.company, branch=self.branch, product=self.product)
        )
        self.assertEqual(total_stock, Decimal("6.000"))
