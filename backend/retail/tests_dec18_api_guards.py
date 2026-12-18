"""بند L-036 — حراس API ترجع 400 لا 500.

1) تعديل بنود تسوية عبر API كان يرمي NotImplementedError (500).
2) حذف تحويل فرع مشحون كان يرمي ValueError (500) بدل رسالة 400.
"""

import datetime
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from types import SimpleNamespace

from django.db import connection, transaction
from django.test import TestCase, TransactionTestCase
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


class AdjustmentPostingConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def test_posting_wins_against_concurrent_draft_edit(self):
        from rest_framework.exceptions import ValidationError

        from retail.serializers import StockAdjustmentSerializer
        from retail.services import post_stock_adjustment

        company, branch, user = make_company()
        product = Product.objects.create(company=company, name="صنف", sku="ADJ-RACE", purchase_price=Decimal("10"))
        Stock.objects.create(company=company, branch=branch, product=product, quantity=Decimal("10"))
        adjustment = StockAdjustment.objects.create(
            company=company, branch=branch, adjustment_date=datetime.date.today()
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment, product=product, system_quantity=Decimal("10"), counted_quantity=Decimal("8")
        )
        edit_ready = threading.Event()

        def try_edit():
            try:
                draft = StockAdjustment.objects.get(pk=adjustment.pk)
                serializer = StockAdjustmentSerializer(
                    draft,
                    data={"lines": [{"product": product.pk, "counted_quantity": "7"}]},
                    partial=True,
                    context={"request": SimpleNamespace(user=user)},
                )
                serializer.is_valid(raise_exception=True)
                if draft.status != StockAdjustment.Status.DRAFT:
                    raise AssertionError("Expected the concurrent read to see the uncommitted draft")
                edit_ready.set()
                try:
                    serializer.save()
                except ValidationError:
                    return False
                return True
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                post_stock_adjustment(adjustment, created_by=user)
                edit = pool.submit(try_edit)
                self.assertTrue(edit_ready.wait(timeout=10))
            self.assertFalse(edit.result(timeout=10))
        adjustment.refresh_from_db()
        self.assertEqual(adjustment.status, StockAdjustment.Status.POSTED)
        self.assertEqual(adjustment.lines.get().counted_quantity, Decimal("8"))
        self.assertEqual(Stock.objects.get(company=company, branch=branch, product=product).quantity, Decimal("8"))
