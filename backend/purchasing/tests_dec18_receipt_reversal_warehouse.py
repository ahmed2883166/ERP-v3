"""بند وكيل C — عكس الاستلام لا يحلّ المخزن من الافتراضي الحالي.

الافتراضي يتغيّر بعد الترحيل، فالعكس الذي يقرأ «الافتراضي» يسحب من مخزن
غير مخزن الاستلام أو يفشل والرصيد موجود في غيره. المصدر الصحيح هو حركة
المخزون الأصلية.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.clock import today as clock_today
from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from purchasing.models import (
    GoodsReceiptLine,
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
)
from purchasing.services import (
    post_goods_receipt,
    post_purchase_invoice,
    reverse_goods_receipt,
    reverse_purchase_invoice,
)
from purchasing.tests import make_company
from retail.models import Product, Stock, StockMovement
from warehouses.models import Warehouse


class ReceiptReversalWarehouseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.w1 = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="WH-1", name="المخزن الأصلي", is_default=True
        )
        cls.w2 = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="WH-2", name="المخزن الجديد", is_default=False
        )
        cls.seq = 0

    def setUp(self):
        self.supplier.refresh_from_db()
        self.w1.refresh_from_db()
        self.w2.refresh_from_db()

    def _product(self, sku):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )

    def _order(self, product):
        self.seq += 1
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PO-WH{self.seq}",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        line = PurchaseOrderLine.objects.create(
            order=order, product=product, quantity=Decimal("10"), unit_cost=Decimal("100"), tax_rate=Decimal("0")
        )
        return order, line

    def _switch_default(self):
        """الافتراضي يتغيّر بعد الترحيل — سيناريو العيب نفسه."""
        Warehouse.objects.filter(pk=self.w1.pk).update(is_default=False)
        Warehouse.objects.filter(pk=self.w2.pk).update(is_default=True)
        self.w1.refresh_from_db()
        self.w2.refresh_from_db()

    def _quantity(self, warehouse, product):
        row = Stock.objects.filter(branch=self.branch, warehouse=warehouse, product=product).first()
        return row.quantity if row is not None else Decimal("0")

    def test_direct_invoice_reversal_uses_the_receipt_warehouse_not_the_new_default(self):
        product = self._product("WH-DIRECT")
        order, pol = self._order(product)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number="PI-WH-DIRECT",
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            purchase_order_line=pol,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        # بند ورقة القرار ٢: أمر لم تُستلم بضاعته — لا مخزون في أي مخزن،
        # والقيمة معلَّقة على 2020 حتى إذن الاستلام.
        self.assertEqual(self._quantity(self.w1, product), Decimal("0.000"))
        self.assertEqual(self._quantity(self.w2, product), Decimal("0.000"))
        from accounting.services import trial_balance

        def _grni():
            rows = trial_balance(self.company, date_to=self.today)["rows"]
            return next((str(row["closing_balance"]) for row in rows if row["code"] == "2020"), "0.00")

        self.assertEqual(_grni(), "1000.00")

        self._switch_default()
        reverse_purchase_invoice(invoice, user=self.user)

        # العكس يعكس القيد وحده: لا طبقات تُسحب، و2020 يرجع صفرًا.
        self.assertEqual(self._quantity(self.w1, product), Decimal("0.000"))
        self.assertEqual(self._quantity(self.w2, product), Decimal("0.000"))
        self.assertEqual(_grni(), "0.00")

    def test_goods_receipt_without_warehouse_reverses_from_the_recorded_warehouse(self):
        product = self._product("WH-GRN")
        order, pol = self._order(product)
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            warehouse=None,
            number="GRN-WH-1",
            receipt_date=self.today,
        )
        GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=product,
            received_quantity=Decimal("10"),
            unit_cost=Decimal("100"),
        )
        post_goods_receipt(grn, user=self.user)
        # الاستلام بلا مخزن حلّ إلى الافتراضي وقت الترحيل (WH-1).
        self.assertEqual(self._quantity(self.w1, product), Decimal("10.000"))

        self._switch_default()
        reverse_goods_receipt(grn, user=self.user)

        self.assertEqual(self._quantity(self.w1, product), Decimal("0.000"))
        self.assertEqual(self._quantity(self.w2, product), Decimal("0.000"))

    def _posted_grn_for_entry_date_test(self, suffix):
        self.today = clock_today() - datetime.timedelta(days=2)
        product = self._product(f"ENTRY-{suffix}")
        order, pol = self._order(product)
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number=f"GRN-ENTRY-{suffix}",
            receipt_date=self.today,
            warehouse=self.w1,
        )
        line = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=product,
            received_quantity=Decimal("2"),
            unit_cost=Decimal("100"),
        )
        post_goods_receipt(grn, user=self.user)
        return grn, line

    def test_reverse_goods_receipt_without_entry_date_keeps_existing_dates(self):
        grn, line = self._posted_grn_for_entry_date_test("DEFAULT")
        original_entry_date = grn.journal_entry.entry_date

        reverse_goods_receipt(grn, user=self.user)

        movement = StockMovement.objects.filter(source_id=str(line.pk)).order_by("pk").last()
        reversal_entry = grn.journal_entry.reversals.get()
        self.assertEqual(movement.movement_date, clock_today())
        self.assertEqual(reversal_entry.entry_date, max(clock_today(), original_entry_date))

    def test_reverse_goods_receipt_entry_date_applies_to_stock_and_journal(self):
        grn, line = self._posted_grn_for_entry_date_test("EXPLICIT")
        requested_date = self.today + datetime.timedelta(days=1)

        reverse_goods_receipt(grn, user=self.user, entry_date=requested_date)

        movement = StockMovement.objects.filter(source_id=str(line.pk)).order_by("pk").last()
        self.assertEqual(movement.movement_date, requested_date)
        self.assertEqual(grn.journal_entry.reversals.get().entry_date, requested_date)

    def test_reverse_goods_receipt_rejects_entry_date_before_document(self):
        grn, _line = self._posted_grn_for_entry_date_test("BEFORE")
        requested_date = self.today - datetime.timedelta(days=1)

        with self.assertRaisesMessage(ValueError, "يسبق تاريخ إذن الاستلام الأصلي"):
            reverse_goods_receipt(grn, user=self.user, entry_date=requested_date)

        grn.refresh_from_db()
        self.assertEqual(grn.status, GoodsReceiptNote.Status.POSTED)
        self.assertFalse(grn.journal_entry.reversals.exists())
