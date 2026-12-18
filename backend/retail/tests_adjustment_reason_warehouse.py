from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from audit.models import AuditLog
from core.services import create_company_with_setup
from retail.costing import receive_stock
from retail.models import Product, Stock, StockAdjustment, StockAdjustmentLine, StockMovement
from retail.services import post_stock_adjustment
from retail.tests import make_company
from warehouses.models import Warehouse

D = Decimal


class AdjustmentReasonWarehouseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.a = Warehouse.objects.create(company=cls.company, branch=cls.branch, name="مخزن أ", code="ADJ-A")
        cls.b = Warehouse.objects.create(company=cls.company, branch=cls.branch, name="مخزن ب", code="ADJ-B")
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف للتسوية",
            sku="ADJ-WH",
            cost_method="FIFO",
            purchase_price=D("10"),
        )
        for warehouse, quantity in [(cls.a, "4"), (cls.b, "9")]:
            receive_stock(
                company=cls.company,
                branch=cls.branch,
                warehouse=warehouse,
                product=cls.product,
                quantity=D(quantity),
                unit_cost=D("10"),
                source_type="test",
                source_id=warehouse.code,
            )

    def _adjustment(self, warehouse=None, *, counted="2"):
        row = StockAdjustment.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=warehouse or self.a,
            kind=StockAdjustment.Kind.ADJUSTMENT,
            reason_kind=StockAdjustment.Reason.DAMAGE,
            adjustment_date=timezone.localdate(),
        )
        StockAdjustmentLine.objects.create(
            adjustment=row,
            product=self.product,
            system_quantity=D("4"),
            counted_quantity=D(counted),
        )
        return row

    def test_rejects_request_warehouse_other_than_persisted_scope_when_object_is_stale(self):
        row = self._adjustment()
        StockAdjustment.objects.filter(pk=row.pk).update(warehouse=self.b)
        with self.assertRaisesMessage(ValueError, "مخزن الترحيل لا يطابق"):
            post_stock_adjustment(row, created_by=self.user, warehouse=self.a)
        row.refresh_from_db()
        self.assertEqual(row.status, StockAdjustment.Status.DRAFT)
        self.assertEqual(row.number, "")
        self.assertEqual(row.warehouse, self.b)
        self.assertFalse(JournalEntry.objects.filter(company=self.company, source_type="stock_adjustment").exists())
        self.assertFalse(StockMovement.objects.filter(company=self.company, source_type="stock_adjustment").exists())

    def test_persisted_warehouse_is_used_and_reason_does_not_change_journal_key(self):
        row = self._adjustment()
        post_stock_adjustment(row, created_by=self.user)
        self.assertEqual(Stock.objects.get(warehouse=self.a, product=self.product).quantity, D("2"))
        self.assertEqual(Stock.objects.get(warehouse=self.b, product=self.product).quantity, D("9"))
        journal = JournalEntry.objects.get(company=self.company, source_type="stock_adjustment", source_id=str(row.pk))
        self.assertIn("تلف", journal.description)

    def test_posted_adjustment_and_lines_remain_read_only(self):
        row = post_stock_adjustment(self._adjustment(), created_by=self.user)
        row.warehouse = self.b
        with self.assertRaisesMessage(ValueError, "لا تُعدَّل"):
            row.save(update_fields=["warehouse"])
        line = row.lines.get()
        line.counted_quantity = D("3")
        with self.assertRaisesMessage(ValueError, "لا تُعدَّل"):
            line.save(update_fields=["counted_quantity"])
        with self.assertRaisesMessage(ValueError, "لا تُعدَّل"):
            line.delete()
        client = APIClient()
        client.force_authenticate(user=self.user)
        response = client.patch(f"/api/retail/adjustments/{row.pk}/", {"reason_kind": "LOSS"}, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        row.refresh_from_db()
        self.assertEqual(row.reason_kind, StockAdjustment.Reason.DAMAGE)
        self.assertEqual(row.warehouse, self.a)

    def test_reason_is_explicit_before_post_and_has_complete_audit(self):
        row = self._adjustment()
        StockAdjustment.objects.filter(pk=row.pk).update(reason_kind=StockAdjustment.Reason.UNSPECIFIED)
        with self.assertRaisesMessage(ValueError, "اختر سبب"):
            post_stock_adjustment(row, created_by=self.user)
        row.refresh_from_db()
        self.assertEqual(row.status, StockAdjustment.Status.DRAFT)
        self.assertEqual(row.number, "")
        self.assertFalse(JournalEntry.objects.filter(company=self.company, source_type="stock_adjustment").exists())
        row.reason_kind = StockAdjustment.Reason.DAMAGE
        row.save(update_fields=["reason_kind"])
        post_stock_adjustment(row, created_by=self.user)
        event = AuditLog.objects.get(
            company=self.company, resource_type="stock_adjustment", object_id=row.pk, action="post"
        )
        self.assertEqual(event.details["reason_kind"], "DAMAGE")
        self.assertEqual(event.details["warehouse_id"], self.a.pk)
        self.assertEqual(event.details["warehouse"], self.a.code)

    def test_posted_header_blocks_company_notes_and_queryset_updates(self):
        row = post_stock_adjustment(self._adjustment(), created_by=self.user)
        other = create_company_with_setup(name="شركة أخرى للتسوية")
        row.company = other
        with self.assertRaisesMessage(ValueError, "لا تُعدَّل"):
            row.save(update_fields=["company"])
        row.refresh_from_db()
        row.notes = "تعديل ملاحظات الترحيل"
        with self.assertRaisesMessage(ValueError, "لا تُعدَّل"):
            row.save(update_fields=["notes"])
        for values in (
            {"company_id": other.pk},
            {"notes": "ملاحظات جديدة"},
            {"status": "DRAFT"},
            {"warehouse": self.b},
        ):
            with self.subTest(values=values), self.assertRaisesMessage(ValueError, "لا تُعدَّل"):
                StockAdjustment.objects.filter(pk=row.pk).update(**values)
        row.refresh_from_db()
        self.assertEqual(
            (row.company_id, row.status, row.notes, row.warehouse_id),
            (self.company.pk, StockAdjustment.Status.POSTED, "", self.a.pk),
        )

    def test_posted_line_blocks_queryset_update_delete_and_reparenting(self):
        row = post_stock_adjustment(self._adjustment(), created_by=self.user)
        draft = self._adjustment(warehouse=self.b)
        line = row.lines.get()
        candidates = StockAdjustmentLine.objects.filter(pk=line.pk)
        with self.assertRaisesMessage(ValueError, "لا تُعدَّل"):
            candidates.update(counted_quantity=D("3"))
        with self.assertRaisesMessage(ValueError, "لا تُعدَّل"):
            candidates.delete()
        with self.assertRaisesMessage(ValueError, "لا تُعدَّل"):
            candidates.update(adjustment=draft)
        line.adjustment = draft
        with self.assertRaisesMessage(ValueError, "لا تُعدَّل"):
            line.save(update_fields=["adjustment"])
        line.refresh_from_db()
        self.assertEqual((line.adjustment_id, line.counted_quantity), (row.pk, D("2")))
        self.assertEqual(draft.lines.count(), 1)
