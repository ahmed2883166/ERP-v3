"""ترقيم تحويلات المخازن وقت الترحيل لا وقت الإنشاء."""

import datetime

from django.test import TestCase

from retail.tests import make_company

from warehouses.models import Warehouse, WarehouseTransfer
from warehouses.services import post_warehouse_transfer

from .tests import _product, _receive
from core.dates_ar import fmt_date_ar


class WarehouseTransferNumberingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="A", name="مخزن أ", is_default=True
        )
        self.wh_b = Warehouse.objects.create(company=self.company, branch=self.branch, code="B", name="مخزن ب")
        self.product = _product(self.company, "W-NUM")
        _receive(self.company, self.branch, self.product, 10, 50, warehouse=self.wh_a)

    def _draft(self, qty=2, on_date=None):
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            number="",
            transfer_date=on_date or datetime.date.today(),
        )
        transfer.lines.create(product=self.product, quantity=qty)
        return transfer

    def test_draft_has_no_number_and_posting_assigns_it(self):
        transfer = self._draft()
        self.assertEqual(transfer.number, "")
        post_warehouse_transfer(transfer, created_by=self.user)
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, WarehouseTransfer.Status.POSTED)
        self.assertTrue(transfer.number.startswith("WT-"))
        self.assertNotEqual(transfer.number, f"WT-{transfer.pk:05d}")

    def test_many_drafts_coexist_without_numbers(self):
        # الفهرس الجزئي لا يقيّد إلا المرحّلة: عشرة مسودات بلا رقم لا تتصادم.
        drafts = [self._draft(qty=1) for _ in range(10)]
        self.assertEqual(WarehouseTransfer.objects.filter(pk__in=[d.pk for d in drafts]).count(), 10)
        self.assertFalse(WarehouseTransfer.objects.filter(pk__in=[d.pk for d in drafts]).exclude(number="").exists())

    def test_posting_backdated_before_last_posted_refused(self):
        newer = self._draft(qty=1)
        post_warehouse_transfer(newer, created_by=self.user)
        older = self._draft(qty=1, on_date=datetime.date.today() - datetime.timedelta(days=5))
        with self.assertRaises(ValueError) as ctx:
            post_warehouse_transfer(older, created_by=self.user)
        self.assertIn(fmt_date_ar(datetime.date.today()), str(ctx.exception))
        older.refresh_from_db()
        self.assertEqual(older.status, WarehouseTransfer.Status.DRAFT)
        self.assertEqual(older.number, "")

    def test_posting_on_same_date_as_last_posted_allowed(self):
        first = self._draft(qty=1)
        post_warehouse_transfer(first, created_by=self.user)
        second = self._draft(qty=1)
        post_warehouse_transfer(second, created_by=self.user)
        second.refresh_from_db()
        self.assertEqual(second.status, WarehouseTransfer.Status.POSTED)
        self.assertNotEqual(second.number, first.number)
