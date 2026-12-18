"""تعديل تسوية المخزون: بنود محمية، وفرع/نوع مرحّل مرفوض، ولقطة المسودة تُعاد.

العيب المؤكد على main: `StockAdjustmentSerializer` بلا `update` صريح،
فالـupdate الافتراضي يسمح بتغيير فرع مستند مرحّل (فيخالف المستند حركته
وقيده) وبكتابة بنود متداخلة (500 من RelatedManager.set) مع لقطة
system_quantity قديمة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from core.models import Branch
from retail.costing import receive_stock
from retail.models import Product, StockAdjustment, StockAdjustmentLine
from retail.services import post_stock_adjustment
from retail.tests import make_company


class StockAdjustmentUpdateGuardTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف تعديل",
            sku="UPD-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _draft(self, counted=Decimal("3")):
        adjustment = StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            kind=StockAdjustment.Kind.ADJUSTMENT,
            reason_kind=StockAdjustment.Reason.COUNT,
            adjustment_date=datetime.date.today(),
            created_by=self.user,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment, product=self.product, system_quantity=Decimal("0"), counted_quantity=counted
        )
        return adjustment

    def test_posted_branch_change_is_rejected(self):
        adjustment = self._draft()
        post_stock_adjustment(adjustment, created_by=self.user)
        response = self.client.patch(
            f"/api/retail/adjustments/{adjustment.pk}/", {"branch": self.other_branch.pk}, format="json"
        )
        self.assertEqual(response.status_code, 400, response.content)
        adjustment.refresh_from_db()
        self.assertEqual(adjustment.branch_id, self.branch.pk)

    def test_posted_kind_change_is_rejected(self):
        adjustment = self._draft()
        post_stock_adjustment(adjustment, created_by=self.user)
        response = self.client.patch(f"/api/retail/adjustments/{adjustment.pk}/", {"kind": "COUNT"}, format="json")
        self.assertEqual(response.status_code, 400, response.content)

    def test_draft_branch_change_recomputes_the_snapshot_from_the_new_branch(self):
        receive_stock(
            company=self.company,
            branch=self.other_branch,
            product=self.product,
            quantity=Decimal("4"),
            unit_cost=Decimal("100"),
            created_by=self.user,
        )
        adjustment = self._draft()
        response = self.client.patch(
            f"/api/retail/adjustments/{adjustment.pk}/", {"branch": self.other_branch.pk}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        line = adjustment.lines.get()
        self.assertEqual(line.system_quantity, Decimal("4"))

    def test_blank_draft_in_two_empty_branches_still_recomputes(self):
        adjustment = self._draft()
        self.assertEqual(adjustment.lines.get().system_quantity, Decimal("0"))
        response = self.client.patch(
            f"/api/retail/adjustments/{adjustment.pk}/", {"branch": self.other_branch.pk}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        adjustment.refresh_from_db()
        self.assertEqual(adjustment.branch_id, self.other_branch.pk)
        self.assertEqual(adjustment.lines.get().system_quantity, Decimal("0"))

    def test_lines_cannot_be_rewritten(self):
        adjustment = self._draft()
        response = self.client.patch(
            f"/api/retail/adjustments/{adjustment.pk}/",
            {"lines": [{"product": self.product.pk, "counted_quantity": "9"}]},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(adjustment.lines.get().counted_quantity, Decimal("3"))


class PostedAdjustmentOutsideRequestTests(TransactionTestCase):
    """`post_stock_adjustment` تُستدعى من أمر إداري بلا طلب: لازم تفتح
    معاملتها بنفسها، وإلا `select_for_update` يرمي TransactionManagementError."""

    def test_posting_works_without_an_enclosing_request_transaction(self):
        company, branch, user = make_company()
        product = Product.objects.create(
            company=company,
            name="صنف أمر",
            sku="UPD-CMD",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        adjustment = StockAdjustment.objects.create(
            company=company,
            branch=branch,
            kind=StockAdjustment.Kind.ADJUSTMENT,
            reason_kind=StockAdjustment.Reason.COUNT,
            adjustment_date=datetime.date.today(),
            created_by=user,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment, product=product, system_quantity=Decimal("0"), counted_quantity=Decimal("2")
        )
        post_stock_adjustment(adjustment, created_by=user)
        adjustment.refresh_from_db()
        self.assertEqual(adjustment.status, StockAdjustment.Status.POSTED)

    def test_draft_branch_change_persists_the_new_snapshot(self):
        company, branch, user = make_company()
        other = Branch.objects.create(company=company, name="فرع أمر")
        product = Product.objects.create(
            company=company,
            name="صنف لقطة",
            sku="UPD-SNAP",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        receive_stock(
            company=company,
            branch=other,
            product=product,
            quantity=Decimal("7"),
            unit_cost=Decimal("100"),
            created_by=user,
        )
        adjustment = StockAdjustment.objects.create(
            company=company,
            branch=branch,
            kind=StockAdjustment.Kind.ADJUSTMENT,
            reason_kind=StockAdjustment.Reason.COUNT,
            adjustment_date=datetime.date.today(),
            created_by=user,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment, product=product, system_quantity=Decimal("0"), counted_quantity=Decimal("2")
        )
        client = APIClient()
        client.force_authenticate(user=user)
        response = client.patch(f"/api/retail/adjustments/{adjustment.pk}/", {"branch": other.pk}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        adjustment.refresh_from_db()
        self.assertEqual(adjustment.branch_id, other.pk)
        line = adjustment.lines.get()
        line.refresh_from_db()
        self.assertEqual(line.system_quantity, Decimal("7"))
