"""مخزن مرتجع المشتريات: من حركة الاستلام الأصلية لا من الافتراضي الحالي.

فاتورة شراء استلمت في مخزن «أ» ثم تغيّر المخزن الافتراضي للفرع إلى «ب»:
المرتجع كان يبحث عن طبقة الفاتورة في «ب» (الافتراضي الجديد) فيرفض
بـ«الكمية المتبقية في طبقة فاتورة الشراء لا تكفي» رغم أن الكمية
موجودة في «أ»، وعكس المرتجع كان يعيد الكمية إلى «ب» لا إلى «أ».
"""

import datetime
from decimal import Decimal
from unittest import mock

from django.test import TestCase

from core.clock import today as clock_today
from partners.services import create_supplier_with_opening
from purchasing.models import (
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseReturn,
    PurchaseReturnLine,
)
from purchasing.services import (
    post_goods_receipt,
    post_purchase_invoice,
    post_purchase_return,
    reverse_purchase_return,
)
from purchasing.tests import make_company
from retail.models import Product, Stock, StockCostLayer, StockMovement
from warehouses.models import Warehouse


class PurchaseReturnWarehouseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.today = datetime.date.today()

    def setUp(self):
        self.supplier.refresh_from_db()
        self.warehouse_a = self._warehouse("WH-A", "المخزن أ")
        self.warehouse_b = self._warehouse("WH-B", "المخزن ب")
        self._switch_default(self.warehouse_a)

    # ------------------------------------------------------------ أدوات
    def _warehouse(self, code, name):
        return Warehouse.objects.create(
            company=self.company,
            branch=self.branch,
            code=code,
            name=name,
            is_default=False,
        )

    def _switch_default(self, warehouse):
        """تغيير المخزن الافتراضي للفرع — كما من شاشة المخازن."""
        Warehouse.objects.filter(company=self.company, branch=self.branch).update(is_default=False)
        warehouse.is_default = True
        warehouse.save(update_fields=["is_default"])

    def _product(self, sku, method):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method=method,
        )

    def _buy(self, product, number, qty, unit_cost):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=self.today,
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal(qty),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice, line

    def _return(self, invoice, invoice_line, product, qty, unit_cost):
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=invoice,
            number=f"PR-{invoice.number}",
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=product,
            invoice_line=invoice_line,
            quantity=Decimal(qty),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        return post_purchase_return(pr, user=self.user)

    def _stock(self, product, warehouse):
        row = Stock.objects.filter(
            company=self.company, branch=self.branch, warehouse=warehouse, product=product
        ).first()
        return row.quantity if row is not None else Decimal("0")

    def _layer_qty(self, product, invoice_line):
        row = StockCostLayer.objects.filter(
            company=self.company,
            branch=self.branch,
            product=product,
            source_type="purchase_invoice_line",
            source_id=str(invoice_line.pk),
        ).first()
        return row.quantity if row is not None else Decimal("0")

    # ------------------------------------------------------------ الاختبارات
    def test_fifo_return_after_default_changed_uses_receipt_warehouse(self):
        """فاتورة على «أ» → الافتراضي «ب» → المرتجع يُخصم من «أ»."""
        product = self._product("FIFO-WH", "FIFO")
        invoice, line = self._buy(product, "PI-A", 10, 50)
        self.assertEqual(self._stock(product, self.warehouse_a), Decimal("10"))

        self._switch_default(self.warehouse_b)
        pr = self._return(invoice, line, product, 4, 50)

        self.assertEqual(pr.lines.get().removed_cost, Decimal("200"))
        self.assertEqual(self._stock(product, self.warehouse_a), Decimal("6"))
        self.assertEqual(self._stock(product, self.warehouse_b), Decimal("0"))
        self.assertEqual(self._layer_qty(product, line), Decimal("6"))

    def test_reverse_return_restores_original_receipt_warehouse(self):
        """عكس المرتجع يعيد الكمية إلى «أ» ولو تغيّر الافتراضي مرة أخرى."""
        product = self._product("FIFO-REV", "FIFO")
        invoice, line = self._buy(product, "PI-B", 10, 50)
        self._switch_default(self.warehouse_b)
        pr = self._return(invoice, line, product, 4, 50)

        warehouse_c = self._warehouse("WH-C", "المخزن ج")
        self._switch_default(warehouse_c)
        reverse_purchase_return(pr, user=self.user)

        self.assertEqual(self._stock(product, self.warehouse_a), Decimal("10"))
        self.assertEqual(self._stock(product, self.warehouse_b), Decimal("0"))
        self.assertEqual(self._stock(product, warehouse_c), Decimal("0"))
        self.assertEqual(self._layer_qty(product, line), Decimal("10"))

    def test_avg_return_after_default_changed_uses_receipt_warehouse(self):
        """AVG: الرصيد العام في «أ» هو الذي يُخصم، لا رصيد «ب»."""
        product = self._product("AVG-WH", "AVG")
        invoice, line = self._buy(product, "PI-C", 10, 50)
        self._switch_default(self.warehouse_b)

        pr = self._return(invoice, line, product, 4, 50)

        self.assertEqual(pr.lines.get().removed_cost, Decimal("200"))
        self.assertEqual(self._stock(product, self.warehouse_a), Decimal("6"))
        self.assertEqual(self._stock(product, self.warehouse_b), Decimal("0"))
        stock_a = Stock.objects.get(
            company=self.company, branch=self.branch, warehouse=self.warehouse_a, product=product
        )
        self.assertEqual(stock_a.average_cost, Decimal("50"))

    def test_return_does_not_consume_stock_of_new_default(self):
        """مخزون «ب» (الافتراضي الجديد) لا يُمسّ ولو كان فيه رصيد كافٍ."""
        product = self._product("FIFO-B", "FIFO")
        invoice, line = self._buy(product, "PI-D", 10, 50)
        # رصيد مستقل في «ب» من فاتورة أخرى.
        self._switch_default(self.warehouse_b)
        invoice_b, _line_b = self._buy(product, "PI-D2", 10, 70)
        self.assertEqual(self._stock(product, self.warehouse_b), Decimal("10"))

        self._switch_default(self.warehouse_a)
        pr = self._return(invoice, line, product, 3, 50)

        self.assertEqual(pr.lines.get().removed_cost, Decimal("150"))
        self.assertEqual(self._stock(product, self.warehouse_a), Decimal("7"))
        self.assertEqual(self._stock(product, self.warehouse_b), Decimal("10"))

    def test_grn_without_warehouse_return_after_default_changed(self):
        """إذن استلام بلا مخزن: دخل الافتراضي وقت الاستلام، فيعود إليه هو."""
        product = self._product("FIFO-GRN", "FIFO")
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PO-GRN",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        order_line = order.lines.create(product=product, quantity=Decimal("10"), unit_cost=Decimal("50"))
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number="GRN-NOWH",
            receipt_date=self.today,
            warehouse=None,
        )
        grn.lines.create(
            goods_receipt=grn,
            purchase_order_line=order_line,
            product=product,
            received_quantity=Decimal("10"),
            unit_cost=Decimal("50"),
        )
        post_goods_receipt(grn, user=self.user)
        self.assertEqual(self._stock(product, self.warehouse_a), Decimal("10"))

        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            number="PI-GRN",
            invoice_date=self.today,
        )
        line = PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            purchase_order_line=order_line,
            goods_receipt_line=grn.lines.get(),
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)

        self._switch_default(self.warehouse_b)
        pr = self._return(invoice, line, product, 4, 50)

        self.assertEqual(pr.lines.get().removed_cost, Decimal("200"))
        self.assertEqual(self._stock(product, self.warehouse_a), Decimal("6"))
        self.assertEqual(self._stock(product, self.warehouse_b), Decimal("0"))

    def test_reverse_independent_return_restores_to_return_warehouse(self):
        """P02: عكس مرتجع مستقل بعد تغيير الافتراضي يعيد الكمية لمخزن المرتجع."""
        product = self._product("FIFO-IND", "FIFO")
        self._buy(product, "PI-E", 10, 50)
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PR-IND",
            return_date=self.today,
        )
        PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=product,
            quantity=Decimal("4"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pr, user=self.user)
        self.assertEqual(self._stock(product, self.warehouse_a), Decimal("6"))

        self._switch_default(self.warehouse_b)
        reverse_purchase_return(pr, user=self.user)

        self.assertEqual(self._stock(product, self.warehouse_a), Decimal("10"))
        self.assertEqual(self._stock(product, self.warehouse_b), Decimal("0"))

    def test_purchase_return_is_atomic_on_late_journal_failure(self):
        """فشل ترحيل القيد بعد خصم المخزون: صفر أثر، لا خصم جزئي."""
        from retail.models import StockMovement

        product = self._product("FIFO-ATOM", "FIFO")
        invoice, line = self._buy(product, "PI-ATOM", 10, 50)
        movements_before = StockMovement.objects.count()

        with mock.patch("purchasing.services.post_journal", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self._return(invoice, line, product, 4, 50)

        self.assertEqual(self._stock(product, self.warehouse_a), Decimal("10"))
        self.assertEqual(self._layer_qty(product, line), Decimal("10"))
        self.assertEqual(StockMovement.objects.count(), movements_before)
        pr = PurchaseReturn.objects.get(number="PR-PI-ATOM")
        self.assertEqual(pr.status, PurchaseReturn.Status.DRAFT)
        self.assertIsNone(pr.journal_entry_id)

    def _posted_independent_return_for_entry_date_test(self, suffix):
        self.today = clock_today() - datetime.timedelta(days=2)
        product = self._product(f"ENTRY-{suffix}", "FIFO")
        self._buy(product, f"PI-ENTRY-{suffix}", 10, 50)
        pr = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PR-ENTRY-{suffix}",
            return_date=self.today,
        )
        line = PurchaseReturnLine.objects.create(
            purchase_return=pr,
            product=product,
            quantity=Decimal("2"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_return(pr, user=self.user)
        return pr, line

    def test_reverse_purchase_return_without_entry_date_keeps_existing_dates(self):
        pr, line = self._posted_independent_return_for_entry_date_test("DEFAULT")
        original_entry_date = pr.journal_entry.entry_date

        reverse_purchase_return(pr, user=self.user)

        movement = (
            StockMovement.objects.filter(source_type="purchase_return_reversal", source_id=str(line.pk))
            .order_by("pk")
            .last()
        )
        reversal_entry = pr.journal_entry.reversals.get()
        self.assertEqual(movement.movement_date, clock_today())
        self.assertEqual(reversal_entry.entry_date, max(clock_today(), original_entry_date))

    def test_reverse_purchase_return_entry_date_applies_to_stock_and_journal(self):
        pr, line = self._posted_independent_return_for_entry_date_test("EXPLICIT")
        requested_date = self.today + datetime.timedelta(days=1)

        reverse_purchase_return(pr, user=self.user, entry_date=requested_date)

        movement = (
            StockMovement.objects.filter(source_type="purchase_return_reversal", source_id=str(line.pk))
            .order_by("pk")
            .last()
        )
        self.assertEqual(movement.movement_date, requested_date)
        self.assertEqual(pr.journal_entry.reversals.get().entry_date, requested_date)

    def test_reverse_purchase_return_rejects_entry_date_before_document(self):
        pr, _line = self._posted_independent_return_for_entry_date_test("BEFORE")
        requested_date = self.today - datetime.timedelta(days=1)

        with self.assertRaisesMessage(ValueError, "يسبق تاريخ المرتجع الأصلي"):
            reverse_purchase_return(pr, user=self.user, entry_date=requested_date)

        pr.refresh_from_db()
        self.assertEqual(pr.status, PurchaseReturn.Status.POSTED)
        self.assertFalse(pr.journal_entry.reversals.exists())
