"""رصيد مخزون افتتاحي مخصص + منع تعديل الأرصدة مباشرة."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from .costing import stock_value
from .models import OpeningStock, Product, Stock, StockCostLayer, StockMovement
from .services import create_opening_stock, reverse_opening_stock
from .tests import make_company


class OpeningStockTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company, name="صنف", sku="OP1", purchase_price=Decimal("50"), sale_price=Decimal("80")
        )
        cls.today = datetime.date.today()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.product.refresh_from_db()

    def _create_api(self, qty="10", cost="50"):
        return self.client.post(
            "/api/retail/opening-stock/",
            {
                "branch": self.branch.pk,
                "product": self.product.pk,
                "quantity": qty,
                "unit_cost": cost,
                "opening_date": str(self.today),
            },
            format="json",
        )

    def test_create_atomic_balance_movement_layer_journal_3100(self):
        resp = self._create_api()
        self.assertEqual(resp.status_code, 201, resp.content)
        entry = OpeningStock.objects.get(pk=resp.data["id"])
        self.assertEqual(entry.value, Decimal("500.00"))
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=self.product)
        self.assertEqual(stock.quantity, Decimal("10"))
        layer = StockCostLayer.objects.get(company=self.company, product=self.product)
        self.assertEqual((layer.quantity, layer.unit_cost), (Decimal("10"), Decimal("50")))
        mv = StockMovement.objects.get(source_type="opening_stock", source_id=str(entry.pk))
        self.assertEqual((mv.kind, mv.quantity), (StockMovement.Kind.OPENING, Decimal("10")))
        lines = {line.account.code: (line.debit, line.credit) for line in entry.journal_entry.lines.all()}
        self.assertEqual(lines["1200"], (Decimal("500.00"), Decimal("0.00")))
        self.assertEqual(lines["3100"], (Decimal("0.00"), Decimal("500.00")))
        self.assertNotIn("4200", lines)
        self.assertNotIn("5200", lines)
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("500.00"))

    def test_direct_stock_api_write_forbidden(self):
        self._create_api()
        stock = Stock.objects.get(product=self.product)
        for method, url, body in [
            ("post", "/api/retail/stock/", {"branch": self.branch.pk, "product": self.product.pk, "quantity": "99"}),
            ("put", f"/api/retail/stock/{stock.pk}/", {"quantity": "99"}),
            ("patch", f"/api/retail/stock/{stock.pk}/", {"quantity": "99"}),
            ("delete", f"/api/retail/stock/{stock.pk}/", None),
        ]:
            resp = getattr(self.client, method)(url, body, format="json") if body else getattr(self.client, method)(url)
            self.assertEqual(resp.status_code, 405, (method, resp.content))
        stock.refresh_from_db()
        self.assertEqual(stock.quantity, Decimal("10"))

    def test_reverse_documented_not_delete(self):
        entry_id = self._create_api().data["id"]
        # لا حذف ولا تعديل على سجل الافتتاح نفسه
        self.assertIn(self.client.delete(f"/api/retail/opening-stock/{entry_id}/").status_code, (403, 405))
        self.assertIn(
            self.client.patch(f"/api/retail/opening-stock/{entry_id}/", {"quantity": "1"}, format="json").status_code,
            (403, 405),
        )
        # العكس بلا سبب مرفوض
        resp = self.client.post(f"/api/retail/opening-stock/{entry_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.post(
            f"/api/retail/opening-stock/{entry_id}/reverse/", {"reason": "إدخال خاطئ"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        entry = OpeningStock.objects.get(pk=entry_id)
        self.assertEqual(entry.status, OpeningStock.Status.REVERSED)
        self.assertEqual(entry.reversal_reason, "إدخال خاطئ")
        self.assertIsNotNone(entry.reversal_journal_entry)
        self.assertEqual(Stock.objects.get(product=self.product).quantity, Decimal("0"))
        self.assertEqual(StockCostLayer.objects.get(product=self.product).quantity, Decimal("0"))
        self.assertTrue(
            StockMovement.objects.filter(
                source_type="opening_stock", kind=StockMovement.Kind.OPENING_REVERSAL, quantity=Decimal("-10")
            ).exists()
        )
        # عكس ثانٍ مرفوض
        resp = self.client.post(f"/api/retail/opening-stock/{entry_id}/reverse/", {"reason": "مرة أخرى"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_avg_opening_and_reverse(self):
        self.product.cost_method = "AVG"
        self.product.save(update_fields=["cost_method"])
        entry = create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("4"),
            unit_cost=Decimal("25"),
            opening_date=self.today,
            created_by=self.user,
        )
        stock = Stock.objects.get(product=self.product)
        self.assertEqual((stock.quantity, stock.average_cost), (Decimal("4"), Decimal("25")))
        self.assertFalse(StockCostLayer.objects.filter(product=self.product).exists())
        reverse_opening_stock(entry, reason="تصحيح", created_by=self.user)
        stock.refresh_from_db()
        self.assertEqual(stock.quantity, Decimal("0"))

    def test_invalid_inputs_rejected_atomically(self):
        for qty, cost in [("0", "50"), ("-1", "50"), ("10", "-5"), ("abc", "50")]:
            resp = self._create_api(qty, cost)
            self.assertEqual(resp.status_code, 400, (qty, cost, resp.content))
        self.assertFalse(OpeningStock.objects.exists())
        self.assertFalse(Stock.objects.filter(product=self.product, quantity__gt=0).exists())
