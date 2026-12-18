"""بند وكيل C — صرف مواد لمشروع وتوابعه لصنف متتبع بالتشغيلة.

الصرف كان يخصم من رصيد التشغيلات، والمرتجع/العكس يردّان الكمية للمخزون
العام وحده — فيبقى رصيد التشغيلات ناقصًا ويختلف عن رصيد المخزون.
الآن شرائح التشغيلات تُحفظ على الصرفية ويُعاد/يُخصم رصيدها بعينه.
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
from retail.models import Product, ProductBatch, Stock
from retail.tracking import receive_batch
from warehouses.models import Warehouse

from .models import Contract, MaterialIssue, Project
from .services import (
    create_material_issue_return,
    post_material_issue,
    post_material_issue_return,
    reverse_material_issue,
    reverse_material_issue_return,
)


class MaterialIssueBatchTrackingTests(TestCase):
    def setUp(self):
        company = create_company_with_setup(name="شركة صرف مواد بتشغيلة")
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
            company=company,
            branch=branch,
            name="مشروع",
            client=customer,
            status=Project.Status.ACTIVE,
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
            sku="MI-BATCH-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
            tracking_mode=Product.TrackingMode.BATCH,
        )
        today = timezone.localdate()
        # تشغيلتان: الأقرب انتهاءً أولًا في الصرف (4 ثم 6).
        self.batch_soon = receive_batch(
            company=company,
            branch=branch,
            product=self.product,
            batch_number="B-SOON",
            expiry_date=today + timedelta(days=30),
            quantity=Decimal("4"),
            unit_cost=Decimal("100"),
        )
        self.batch_late = receive_batch(
            company=company,
            branch=branch,
            product=self.product,
            batch_number="B-LATE",
            expiry_date=today + timedelta(days=300),
            quantity=Decimal("6"),
            unit_cost=Decimal("120"),
        )
        for batch, source in ((self.batch_soon, "mi-recv-1"), (self.batch_late, "mi-recv-2")):
            receive_stock(
                company=company,
                branch=branch,
                product=self.product,
                quantity=batch.quantity,
                unit_cost=batch.unit_cost,
                source_type="test",
                source_id=source,
                warehouse=self.warehouse,
                batch=batch,
            )

    def _posted_issue(self, quantity="6"):
        issue = MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=self.product,
            quantity=Decimal(quantity),
            issue_date=timezone.localdate(),
        )
        return post_material_issue(issue.pk, company=self.company, actor=self.user)

    def _return(self, issue, quantity):
        document = create_material_issue_return(
            company=self.company,
            material_issue=issue,
            quantity=Decimal(quantity),
            warehouse=self.warehouse,
            return_date=timezone.localdate(),
            user=self.user,
        )
        return post_material_issue_return(document.pk, company=self.company, actor=self.user)

    def _batch_quantity(self, batch):
        batch.refresh_from_db()
        return batch.quantity

    def _stock_total(self):
        return sum(
            row.quantity for row in Stock.objects.filter(company=self.company, branch=self.branch, product=self.product)
        )

    def _batch_total(self):
        return sum(
            row.quantity
            for row in ProductBatch.objects.filter(company=self.company, branch=self.branch, product=self.product)
        )

    def test_issue_consumes_batches_oldest_expiry_first_and_records_them(self):
        issue = self._posted_issue("6")

        self.assertEqual(self._batch_quantity(self.batch_soon), Decimal("0.000"))
        self.assertEqual(self._batch_quantity(self.batch_late), Decimal("4.000"))
        self.assertEqual(
            [(chunk["batch_id"], Decimal(chunk["quantity"])) for chunk in issue.batch_breakdown],
            [(self.batch_soon.pk, Decimal("4")), (self.batch_late.pk, Decimal("2"))],
        )

    def test_return_restores_the_same_batch_balance(self):
        issue = self._posted_issue("6")
        document = self._return(issue, "3")

        self.assertEqual(self._batch_quantity(self.batch_soon), Decimal("3.000"))
        self.assertEqual(self._batch_quantity(self.batch_late), Decimal("4.000"))
        self.assertEqual(
            [(chunk["batch_id"], Decimal(chunk["quantity"])) for chunk in document.batch_breakdown],
            [(self.batch_soon.pk, Decimal("3"))],
        )
        self.assertEqual(self._stock_total(), self._batch_total())
        self.assertEqual(self._stock_total(), Decimal("7.000"))

    def test_second_return_continues_after_the_first_slice(self):
        issue = self._posted_issue("6")
        self._return(issue, "3")
        document = self._return(issue, "3")

        self.assertEqual(self._batch_quantity(self.batch_soon), Decimal("4.000"))
        self.assertEqual(self._batch_quantity(self.batch_late), Decimal("6.000"))
        self.assertEqual(
            [(chunk["batch_id"], Decimal(chunk["quantity"])) for chunk in document.batch_breakdown],
            [(self.batch_soon.pk, Decimal("1")), (self.batch_late.pk, Decimal("2"))],
        )
        self.assertEqual(self._stock_total(), self._batch_total())

    def test_reverse_return_takes_the_quantity_back_out_of_the_same_batches(self):
        issue = self._posted_issue("6")
        document = self._return(issue, "3")

        reverse_material_issue_return(document.pk, company=self.company, actor=self.user)

        self.assertEqual(self._batch_quantity(self.batch_soon), Decimal("0.000"))
        self.assertEqual(self._batch_quantity(self.batch_late), Decimal("4.000"))
        self.assertEqual(self._stock_total(), self._batch_total())
        # مرتجع جديد بعد العكس يبدأ من نفس الشريحة من جديد.
        again = self._return(issue, "3")
        self.assertEqual(self._batch_quantity(self.batch_soon), Decimal("3.000"))
        self.assertEqual(
            [(chunk["batch_id"], Decimal(chunk["quantity"])) for chunk in again.batch_breakdown],
            [(self.batch_soon.pk, Decimal("3"))],
        )
        self.assertEqual(self._stock_total(), self._batch_total())

    def test_reverse_issue_restores_every_batch(self):
        issue = self._posted_issue("6")

        reverse_material_issue(issue.pk, company=self.company, actor=self.user)

        self.assertEqual(self._batch_quantity(self.batch_soon), Decimal("4.000"))
        self.assertEqual(self._batch_quantity(self.batch_late), Decimal("6.000"))
        self.assertEqual(self._stock_total(), self._batch_total())

    def test_reverse_issue_after_a_posted_return_is_rejected(self):
        issue = self._posted_issue("6")
        self._return(issue, "3")

        with self.assertRaisesMessage(ValueError, "مرتجع مرحّل"):
            reverse_material_issue(issue.pk, company=self.company, actor=self.user)

        issue.refresh_from_db()
        self.assertEqual(issue.status, MaterialIssue.Status.POSTED)
        self.assertEqual(self._batch_quantity(self.batch_soon), Decimal("3.000"))
        self.assertEqual(self._stock_total(), self._batch_total())
