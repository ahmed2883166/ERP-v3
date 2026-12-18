"""تكلفة إضافية على رصيد AVG قديم غير مهيأ.

العيب: `compute_landed_allocations` كانت تقرأ `stock.average_cost` مباشرة،
والرصيد القديم غير المهيأ (`average_cost=0`، `average_cost_initialized=False`)
يقيّمه محرك التكلفة بسعر الشراء (`_avg_unit_cost`). فكانت الزيادة تُحسب على
أساس صفر فتمحو قيمة المخزون: ١٠ وحدات بسعر ١٠٠ (قيمة ١٠٠٠) تصير بعد إضافة
تكلفة ٥٠ بقيمة ٥٠ فقط. وكان `post_landed_cost` يحفظ المتوسط الجديد بلا
`average_cost_initialized=True`، فيبقى الرصيد «غير مهيأ» ويعود المحرك لسعر
الشراء متجاهلًا الزيادة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalLine
from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from procurement.models import LandedCostDocument, LandedCostLine
from procurement.services import post_landed_cost, reverse_landed_cost
from procurement.tests import make_company
from purchasing.models import (
    GoodsReceiptLine,
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
)
from purchasing.services import post_goods_receipt, post_purchase_invoice
from retail.costing import stock_value
from retail.models import Product, Stock
from warehouses.models import Warehouse


class LandedCostLegacyAvgTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.wh = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="WH-L", name="مخزن", is_default=True
        )
        cls.seq = 0

    def setUp(self):
        self.supplier.refresh_from_db()
        self.wh.refresh_from_db()

    def _product(self, sku):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="AVG",
            tracking_mode=Product.TrackingMode.NONE,
        )

    def _legacy_stock(self, product):
        """فاتورة شراء مرحّلة لبند ٥×١٠٠، ثم رصيد «قديم» غير مهيأ: ١٠ وحدات."""
        self.seq += 1
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PO-L{self.seq}",
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        pol = PurchaseOrderLine.objects.create(
            order=order, product=product, quantity=Decimal("5"), unit_cost=Decimal("100"), tax_rate=Decimal("0")
        )
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            warehouse=self.wh,
            number=f"GRN-L{self.seq}",
            receipt_date=self.today,
        )
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=product,
            received_quantity=Decimal("5"),
            unit_cost=Decimal("100"),
        )
        post_goods_receipt(grn, user=self.user)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            number=f"PI-L{self.seq}",
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            purchase_order_line=pol,
            goods_receipt_line=grl,
            quantity=Decimal("5"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        # الحالة القديمة: رصيد مُدخل قبل تهيئة المتوسط.
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=product, warehouse=self.wh)
        stock.quantity = Decimal("10")
        stock.average_cost = Decimal("0")
        stock.average_cost_initialized = False
        stock.save(update_fields=["quantity", "average_cost", "average_cost_initialized"])
        return invoice

    def _landed(self, invoice, amount="50"):
        self.seq += 1
        doc = LandedCostDocument.objects.create(
            company=self.company,
            branch=self.branch,
            purchase_invoice=invoice,
            supplier=self.supplier,
            number=f"LC-L{self.seq}",
            document_date=self.today,
            total_amount=Decimal(amount),
        )
        LandedCostLine.objects.create(document=doc, kind="FREIGHT", description="شحن", amount=Decimal(amount))
        return post_landed_cost(doc, user=self.user)

    def test_landed_cost_on_uninitialized_avg_keeps_inventory_value(self):
        """١٠ وحدات × ١٠٠ + ٥٠ تكلفة إضافية = متوسط ١٠٥ وقيمة ١٠٥٠."""
        product = self._product("LGA-1")
        invoice = self._legacy_stock(product)
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh), Decimal("1000.00"))

        doc = self._landed(invoice, "50")

        stock = Stock.objects.get(company=self.company, branch=self.branch, product=product, warehouse=self.wh)
        # قبل الإصلاح: المتوسط 5.0000 والعلم False والقيمة 50.00.
        self.assertEqual(stock.average_cost, Decimal("105.0000"))
        self.assertTrue(stock.average_cost_initialized)
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh), Decimal("1050.00"))
        alloc = doc.allocations.get()
        self.assertEqual(alloc.old_unit_cost, Decimal("100.0000"))
        self.assertEqual(alloc.new_unit_cost, Decimal("105.0000"))
        self.assertEqual(alloc.remaining_quantity, Decimal("5"))
        # قيد الترحيل: مدين 1200 بنصيب المتبقي ٥٠ = القيمة الفرعية المضافة.
        debit_1200 = sum(
            (line.debit for line in JournalLine.objects.filter(entry=doc.journal_entry, account__code="1200")),
            Decimal("0"),
        )
        self.assertEqual(debit_1200, Decimal("50.00"))

    def test_reversing_legacy_landed_cost_returns_to_purchase_price(self):
        """العكس يرجع المتوسط ١٠٠ ويبقى مهيأً — لا يعود لصفر ولا يمحو أثرًا."""
        product = self._product("LGA-2")
        invoice = self._legacy_stock(product)
        doc = self._landed(invoice, "50")
        reverse_landed_cost(doc, user=self.user)
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=product, warehouse=self.wh)
        self.assertEqual(stock.average_cost, Decimal("100.0000"))
        self.assertTrue(stock.average_cost_initialized)
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh), Decimal("1000.00"))
