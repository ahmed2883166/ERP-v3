"""بند M-089 — عكس رسمي للتسوية/الجرد المرحّل.

التسوية المرحّلة كانت تُعالج بتسوية معاكسة يدوية بلا ارتباط بالمستند
الأصل. الآن reverse يعكس القيد وحركات المخزون معًا بمستند جديد مربوط
بالأصل، ويُرفض: غير مرحّلة، معكوسة سابقًا، بلا سبب، أو عكس زيادة صُرفت.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from retail.models import Product, Stock, StockAdjustment, StockAdjustmentLine
from retail.services import post_stock_adjustment, reverse_stock_adjustment
from retail.tests import make_company


class StockAdjustmentReversalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="REV-ADJ-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("10"))

    def _posted(self, counted="8"):
        adjustment = StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            kind=StockAdjustment.Kind.ADJUSTMENT,
            number="ADJ-REV-1",
            adjustment_date=datetime.date.today(),
            created_by=self.user,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=self.product,
            system_quantity=Decimal("10"),
            counted_quantity=Decimal(counted),
        )
        post_stock_adjustment(adjustment, created_by=self.user)
        adjustment.refresh_from_db()
        return adjustment

    def _quantity(self):
        return Stock.objects.get(company=self.company, branch=self.branch, product=self.product).quantity

    def test_reversal_restores_stock_and_links_original(self):
        adjustment = self._posted("8")
        self.assertEqual(self._quantity(), Decimal("8"))
        reversal = reverse_stock_adjustment(adjustment, reason="عدّ خاطئ", created_by=self.user)
        reversal.refresh_from_db()
        self.assertEqual(reversal.reverses_id, adjustment.pk)
        self.assertEqual(reversal.status, StockAdjustment.Status.POSTED)
        self.assertEqual(self._quantity(), Decimal("10"))
        # القيد العكسي موجود ومرحّل.
        self.assertIsNotNone(reversal.journal_entry_id)

    def test_double_reversal_is_rejected(self):
        adjustment = self._posted("8")
        reverse_stock_adjustment(adjustment, reason="عدّ خاطئ", created_by=self.user)
        with self.assertRaisesMessage(ValueError, "معكوسة بالفعل"):
            reverse_stock_adjustment(adjustment, reason="مرة تانية", created_by=self.user)

    def test_reason_is_required(self):
        adjustment = self._posted("8")
        with self.assertRaisesMessage(ValueError, "سبب"):
            reverse_stock_adjustment(adjustment, reason="  ", created_by=self.user)

    def test_reversing_gain_after_stock_was_issued_is_rejected(self):
        adjustment = self._posted("12")
        self.assertEqual(self._quantity(), Decimal("12"))
        from retail.costing import consume_stock

        consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("11"),
            source_type="test_sale",
            source_id="S-REV",
        )
        with self.assertRaisesMessage(ValueError, "صُرف جزء"):
            reverse_stock_adjustment(adjustment, reason="خطأ", created_by=self.user)

    def test_api_returns_the_reversal_document(self):
        adjustment = self._posted("8")
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(f"/api/retail/adjustments/{adjustment.pk}/reverse/", {"reason": "عدّ خاطئ"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["status"], StockAdjustment.Status.POSTED)
