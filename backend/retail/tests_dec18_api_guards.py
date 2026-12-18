"""بند L-036 — حراس API ترجع 400 لا 500.

1) تعديل بنود تسوية عبر API كان يرمي NotImplementedError (500).
2) حذف تحويل فرع مشحون كان يرمي ValueError (500) بدل رسالة 400.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from retail.models import Product, Stock, StockAdjustment, StockAdjustmentLine, StockTransfer
from retail.tests import make_company


class AdjustmentLineEditGuardTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="L36-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("10"))
        self.adjustment = StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            kind=StockAdjustment.Kind.ADJUSTMENT,
            number="ADJ-L36-1",
            adjustment_date=datetime.date.today(),
            created_by=self.user,
        )
        StockAdjustmentLine.objects.create(
            adjustment=self.adjustment,
            product=self.product,
            system_quantity=Decimal("10"),
            counted_quantity=Decimal("8"),
        )

    def test_editing_draft_lines_replaces_them(self):
        resp = self.client.patch(
            f"/api/retail/adjustments/{self.adjustment.pk}/",
            {"lines": [{"product": self.product.pk, "counted_quantity": "7"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        line = self.adjustment.lines.get()
        self.assertEqual(line.counted_quantity, Decimal("7"))
        self.assertEqual(line.system_quantity, Decimal("10"))

    def test_update_rechecks_status_on_locked_row(self):
        # نسخة قديمة (DRAFT) والصف في القاعدة رُحّل: الفحص داخل المعاملة
        # على صف مقفول يرفض التعديل — لا النسخة القديمة.
        from rest_framework.exceptions import ValidationError

        from retail.serializers import StockAdjustmentSerializer

        stale = StockAdjustment.objects.get(pk=self.adjustment.pk)
        StockAdjustment.objects.filter(pk=self.adjustment.pk).update(status=StockAdjustment.Status.POSTED)
        serializer = StockAdjustmentSerializer(
            stale,
            data={"lines": [{"product": self.product.pk, "counted_quantity": "7"}]},
            partial=True,
            context={"request": type("R", (), {"user": self.user})()},
        )
        serializer.is_valid(raise_exception=True)
        with self.assertRaisesMessage(ValidationError, "مرحّلة"):
            serializer.save()
        self.assertEqual(StockAdjustmentLine.objects.get(adjustment=self.adjustment).counted_quantity, Decimal("8"))

    def test_editing_posted_adjustment_is_rejected_with_400(self):
        StockAdjustment.objects.filter(pk=self.adjustment.pk).update(status=StockAdjustment.Status.POSTED)
        resp = self.client.patch(
            f"/api/retail/adjustments/{self.adjustment.pk}/",
            {"lines": [{"product": self.product.pk, "counted_quantity": "7"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class StockTransferDeleteGuardTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch,
            number="ST-L36-1",
            transfer_date=datetime.date.today(),
            status=StockTransfer.Status.IN_TRANSIT,
            created_by=self.user,
        )

    def test_deleting_shipped_transfer_returns_400(self):
        resp = self.client.delete(f"/api/retail/transfers/{self.transfer.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(StockTransfer.objects.filter(pk=self.transfer.pk).exists())
