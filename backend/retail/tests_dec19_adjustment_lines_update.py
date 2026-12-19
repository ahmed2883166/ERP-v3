"""بند L-036 (أ) — تعديل بنود تسوية مخزون عبر الـAPI.

قبل الإصلاح: إرسال ``lines`` في PUT/PATCH كان يُسند مدير العلاقات إلى حقل
النموذج فينفجر بخطأ 500. بعد الإصلاح: البنود تُستبدل والرصيد الدفتري
يُعاد حسابه، وتعديل بنود تسوية مرحّلة يُرفض 400 برسالة واضحة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from retail.costing import receive_stock
from retail.models import Product, StockAdjustment
from retail.services import post_stock_adjustment
from retail.tests import make_company

BASE = "/api/retail/adjustments/"


class AdjustmentLinesUpdateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = datetime.date.today()
        self.product_a = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="ADJ-UPD-A",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        self.product_b = Product.objects.create(
            company=self.company,
            name="صنف ب",
            sku="ADJ-UPD-B",
            purchase_price=Decimal("5"),
            sale_price=Decimal("12"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product_a,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="adj-upd-a",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product_b,
            quantity=Decimal("7"),
            unit_cost=Decimal("5"),
            source_type="test",
            source_id="adj-upd-b",
        )

    def _create(self):
        response = self.client.post(
            BASE,
            {
                "branch": self.branch.pk,
                "adjustment_date": self.today.isoformat(),
                "lines": [{"product": self.product_a.pk, "counted_quantity": "9"}],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        return StockAdjustment.objects.get(pk=response.json()["id"])

    def test_patch_lines_replaces_them_and_recomputes_book_quantity(self):
        adjustment = self._create()
        response = self.client.patch(
            f"{BASE}{adjustment.pk}/",
            {
                "lines": [
                    {"product": self.product_a.pk, "counted_quantity": "12"},
                    {"product": self.product_b.pk, "counted_quantity": "6"},
                ]
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        lines = list(adjustment.lines.order_by("product__sku"))
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0].product_id, self.product_a.pk)
        self.assertEqual(lines[0].counted_quantity, Decimal("12"))
        # الرصيد الدفتري يُقرأ من جديد لا يُترك من البند القديم.
        self.assertEqual(lines[0].system_quantity, Decimal("10"))
        self.assertEqual(lines[1].product_id, self.product_b.pk)
        self.assertEqual(lines[1].system_quantity, Decimal("7"))

    def test_patch_without_lines_keeps_them(self):
        adjustment = self._create()
        response = self.client.patch(f"{BASE}{adjustment.pk}/", {"notes": "ملاحظة"}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(adjustment.lines.count(), 1)

    def test_patch_empty_lines_is_rejected(self):
        adjustment = self._create()
        response = self.client.patch(f"{BASE}{adjustment.pk}/", {"lines": []}, format="json")
        self.assertEqual(response.status_code, 400, response.content)

    def test_posted_adjustment_lines_cannot_be_edited(self):
        adjustment = self._create()
        post_stock_adjustment(adjustment, created_by=self.user)
        adjustment.refresh_from_db()
        self.assertEqual(adjustment.status, StockAdjustment.Status.POSTED)
        before = list(adjustment.lines.values_list("counted_quantity", flat=True))
        response = self.client.patch(
            f"{BASE}{adjustment.pk}/",
            {"lines": [{"product": self.product_a.pk, "counted_quantity": "1"}]},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        after = list(adjustment.lines.values_list("counted_quantity", flat=True))
        self.assertEqual(before, after)
