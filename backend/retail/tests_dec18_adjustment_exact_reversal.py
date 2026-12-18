"""عكس تسوية FIFO موثقة يعيد نفس طبقات المخزون والقيد الأصلي."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import reverse_journal
from retail.costing import adjust_stock_value, consume_stock, receive_stock, stock_value
from retail.models import Product, Stock, StockAdjustment, StockAdjustmentLine, StockCostLayer
from retail.services import post_stock_adjustment, reverse_stock_adjustment
from retail.tests import make_company
from warehouses.models import Warehouse


class ExactAdjustmentReverseTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.product = Product.objects.create(
            company=self.company, name="صنف", sku="ADJ-EXACT", purchase_price=Decimal("8"), cost_method="FIFO"
        )
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="ADJ-EXACT", name="مخزن", is_default=True
        )
        self.day = datetime.date.today()
        self._receive("5", "10", "older")
        self._receive("5", "20", "newer")

    def _receive(self, qty, cost, ref):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            warehouse=self.warehouse,
            quantity=Decimal(qty),
            unit_cost=Decimal(cost),
            movement_date=self.day,
            source_type="test_receipt",
            source_id=ref,
        )

    def _post(self, counted):
        adjustment = StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            adjustment_date=self.day,
            created_by=self.user,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=self.product,
            system_quantity=Decimal("10"),
            counted_quantity=Decimal(counted),
        )
        return post_stock_adjustment(adjustment, created_by=self.user)

    def test_shortage_restores_original_layers_and_flips_every_journal_line(self):
        layers = StockCostLayer.objects.filter(product=self.product, warehouse=self.warehouse)
        lookup = ("pk", "received_date", "quantity", "unit_cost")
        before = list(layers.order_by("pk").values_list(*lookup))
        doc = self._post("3")
        with self.assertRaisesMessage(ValueError, "تسويات المخزون"):
            reverse_journal(doc.journal_entry, created_by=self.user)
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(f"/api/retail/adjustments/{doc.pk}/reverse/", {"reason": "عد خاطئ"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        reversal = StockAdjustment.objects.get(pk=resp.data["id"])
        self.assertEqual(reversal.reverses_id, doc.pk)
        self.assertEqual(list(layers.order_by("pk").values_list(*lookup)), before)
        self.assertEqual(Stock.objects.get(product=self.product, warehouse=self.warehouse).quantity, Decimal("10"))
        self.assertEqual(reversal.journal_entry.reversal_of_id, doc.journal_entry_id)
        orig = doc.journal_entry.lines.values_list("account_id", "branch_id", "debit", "credit")
        reversed_rows = reversal.journal_entry.lines.values_list("account_id", "branch_id", "credit", "debit")
        self.assertCountEqual(orig, reversed_rows)
        with self.assertRaisesMessage(ValueError, "عكس سابق"):
            reverse_stock_adjustment(doc, reason="مرة أخرى", created_by=self.user)

    def test_legacy_adjustment_without_layer_evidence_does_not_change_ledger(self):
        doc = self._post("8")
        doc.lines.update(reversal_basis=[])
        with self.assertRaisesMessage(ValueError, "سجل الطبقات الأصلي ناقص"):
            reverse_stock_adjustment(doc, reason="عد خاطئ", created_by=self.user)
        self.assertFalse(StockAdjustment.objects.filter(reverses=doc).exists())
        doc.journal_entry.refresh_from_db()
        self.assertEqual(doc.journal_entry.status, "POSTED")

    def test_gain_reversal_refuses_if_its_units_spent_even_after_restock(self):
        doc = self._post("12")
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            warehouse=self.warehouse,
            quantity=Decimal("11"),
        )
        self._receive("20", "100", "restock")
        with self.assertRaisesMessage(ValueError, "كمية طبقة أصلية صُرفت"):
            reverse_stock_adjustment(doc, reason="عد خاطئ", created_by=self.user)
        self.assertEqual(Stock.objects.get(product=self.product, warehouse=self.warehouse).quantity, Decimal("21"))
        self.assertFalse(StockAdjustment.objects.filter(reverses=doc).exists())

    def test_gain_reversal_leaves_later_receipt_intact(self):
        doc = self._post("12")
        self._receive("20", "100", "restock")
        reverse_stock_adjustment(doc, reason="عد خاطئ", created_by=self.user)
        self.assertEqual(Stock.objects.get(product=self.product, warehouse=self.warehouse).quantity, Decimal("30"))
        self.assertEqual(StockCostLayer.objects.get(product=self.product, source_id="restock").quantity, Decimal("20"))
        self.assertFalse(
            StockCostLayer.objects.filter(
                product=self.product, source_type="stock_adjustment", source_id=doc.number, quantity__gt=0
            ).exists()
        )

    def test_revalued_layer_is_rejected_without_changing_inventory_or_ledger(self):
        doc = self._post("12")
        applied = adjust_stock_value(
            company=self.company,
            branch=self.branch,
            product=self.product,
            warehouse=self.warehouse,
            amount=Decimal("10"),
            source_type="stock_adjustment",
            source_id=doc.number,
        )
        self.assertEqual(applied, Decimal("10"))
        before = stock_value(self.company, self.branch, self.product, warehouse=self.warehouse)
        with self.assertRaisesMessage(ValueError, "أعيد تقييم طبقة"):
            reverse_stock_adjustment(doc, reason="عد خاطئ", created_by=self.user)
        self.assertEqual(stock_value(self.company, self.branch, self.product, warehouse=self.warehouse), before)
        self.assertFalse(StockAdjustment.objects.filter(reverses=doc).exists())
        doc.journal_entry.refresh_from_db()
        self.assertEqual(doc.journal_entry.status, "POSTED")

    def test_manual_correction_records_reference_and_is_not_a_reversal(self):
        doc = self._post("8")
        doc.lines.update(reversal_basis=[])
        client = APIClient()
        client.force_authenticate(user=self.user)
        payload = {
            "branch": self.branch.pk,
            "correction_of": doc.pk,
            "adjustment_date": self.day.isoformat(),
            "lines": [{"product": self.product.pk, "counted_quantity": "9"}],
        }
        denied = client.post("/api/retail/adjustments/", payload, format="json")
        self.assertEqual(denied.status_code, 400, denied.content)
        payload["notes"] = "تصحيح موثّق بعد مطابقة الجرد والقيد"
        resp = client.post("/api/retail/adjustments/", payload, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        correction = StockAdjustment.objects.get(pk=resp.data["id"])
        self.assertEqual(correction.correction_of_id, doc.pk)
        self.assertIsNone(correction.reverses_id)
        post_stock_adjustment(correction, created_by=self.user)
        with self.assertRaisesMessage(ValueError, "تصحيح يدوي مرحّل"):
            reverse_stock_adjustment(doc, reason="عد خاطئ", created_by=self.user)
        doc.journal_entry.refresh_from_db()
        self.assertEqual(doc.journal_entry.status, "POSTED")
