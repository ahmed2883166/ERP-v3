"""التكلفة المحملة (landed cost) — تغطية الحالات السبع على main.

الحالات: بيع كامل ثم تموين · بيع جزئي · استلامان في نفس اليوم · بلا تموين ·
FIFO · STD · مستند بتاريخ أقدم.

المبدأ المقيس في كل حالة: نصيب البضاعة **المتبقية من الفاتورة** يُرسمل على
المخزون (1200)، ونصيب المباع يذهب إلى تكلفة المبيعات (5000) — ولا تُحمَّل
تكلفة بضاعة بِيعت على بضاعة جديدة دخلت المخزن بعدها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from procurement.models import LandedCostDocument, LandedCostLine
from procurement.services import post_landed_cost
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
from retail.costing import consume_stock, stock_value
from retail.models import Product, Stock, StockCostLayer
from warehouses.models import Warehouse


class LandedCostSevenCasesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.wh = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="WH-LC7", name="مخزن", is_default=True
        )
        cls.seq = 0

    def setUp(self):
        self.supplier.refresh_from_db()
        self.wh.refresh_from_db()

    def _product(self, method="AVG", sku="LC7"):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method=method,
            tracking_mode=Product.TrackingMode.NONE,
        )

    def _receive(self, product, quantity, unit_cost, day):
        self.seq += 1
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PO-LC7-{self.seq}",
            order_date=day,
            status=PurchaseOrder.Status.APPROVED,
        )
        pol = PurchaseOrderLine.objects.create(
            order=order,
            product=product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            warehouse=self.wh,
            number=f"GRN-LC7-{self.seq}",
            receipt_date=day,
        )
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=product,
            received_quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
        )
        post_goods_receipt(grn, user=self.user)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            goods_receipt=grn,
            number=f"PI-LC7-{self.seq}",
            invoice_date=day,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            purchase_order_line=pol,
            goods_receipt_line=grl,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice

    def _sell(self, product, quantity, day):
        return consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(quantity),
            warehouse=self.wh,
            movement_date=day,
            created_by=self.user,
        )

    def _landed(self, invoice, amount, day=None):
        self.seq += 1
        doc = LandedCostDocument.objects.create(
            company=self.company,
            branch=self.branch,
            purchase_invoice=invoice,
            supplier=self.supplier,
            number=f"LC-LC7-{self.seq}",
            document_date=day or self.today,
            total_amount=Decimal(amount),
        )
        LandedCostLine.objects.create(document=doc, kind="FREIGHT", description="شحن", amount=Decimal(amount))
        return post_landed_cost(doc, user=self.user)

    def _debits(self, entry):
        rows = {}
        for line in entry.lines.select_related("account"):
            if line.debit:
                rows[line.account.code] = rows.get(line.account.code, Decimal("0")) + line.debit
        return rows

    # ١) بيع كامل ثم تموين — كل التكلفة على تكلفة المبيعات.
    def test_1_full_sale_then_restock_goes_to_cogs(self):
        product = self._product()
        first = self._receive(product, "10", "100", self.today - datetime.timedelta(days=10))
        self._sell(product, "10", self.today - datetime.timedelta(days=8))
        self._receive(product, "10", "120", self.today - datetime.timedelta(days=3))
        value_before = stock_value(self.company, self.branch, product, self.wh)

        debits = self._debits(self._landed(first, "100").journal_entry)

        self.assertEqual(debits.get("5000"), Decimal("100.00"))
        self.assertNotIn("1200", debits)
        self.assertEqual(stock_value(self.company, self.branch, product, self.wh), value_before)

    # ٢) بيع جزئي — المتبقي يُرسمل، والمباع على 5000.
    def test_2_partial_sale_capitalises_only_the_remainder(self):
        product = self._product()
        first = self._receive(product, "10", "100", self.today - datetime.timedelta(days=10))
        self._sell(product, "4", self.today - datetime.timedelta(days=8))

        debits = self._debits(self._landed(first, "60").journal_entry)

        self.assertEqual(debits.get("1200"), Decimal("36.00"))
        self.assertEqual(debits.get("5000"), Decimal("24.00"))

    # ٣) استلامان في نفس اليوم — الثاني ليس من بضاعة الفاتورة الأولى.
    def test_3_second_receipt_same_day_is_not_the_first_invoice_goods(self):
        product = self._product()
        first = self._receive(product, "10", "100", self.today - datetime.timedelta(days=5))
        # استلام ثانٍ في نفس يوم الأول (يأتي بعده بالمعرّف).
        self._receive(product, "10", "120", self.today - datetime.timedelta(days=5))
        self._sell(product, "10", self.today - datetime.timedelta(days=4))

        debits = self._debits(self._landed(first, "100").journal_entry)

        self.assertEqual(debits.get("5000"), Decimal("100.00"))
        self.assertNotIn("1200", debits)

    # ٤) بلا تموين — بيع كامل ولا استلام بعدها.
    def test_4_full_sale_without_restock_goes_to_cogs(self):
        product = self._product()
        first = self._receive(product, "10", "100", self.today - datetime.timedelta(days=10))
        self._sell(product, "10", self.today - datetime.timedelta(days=8))
        self.assertEqual(
            Stock.objects.get(company=self.company, branch=self.branch, product=product).quantity, Decimal("0")
        )

        debits = self._debits(self._landed(first, "100").journal_entry)

        self.assertEqual(debits.get("5000"), Decimal("100.00"))
        self.assertNotIn("1200", debits)

    # ٥) FIFO — التكلفة ترفع تكلفة الطبقة المتبقية وحدها.
    def test_5_fifo_raises_only_the_remaining_layer_cost(self):
        product = self._product(method="FIFO", sku="LC7-FIFO")
        first = self._receive(product, "10", "100", self.today - datetime.timedelta(days=10))
        self._sell(product, "4", self.today - datetime.timedelta(days=8))

        debits = self._debits(self._landed(first, "60").journal_entry)

        self.assertEqual(debits.get("1200"), Decimal("36.00"))
        self.assertEqual(debits.get("5000"), Decimal("24.00"))
        layer = StockCostLayer.objects.filter(
            company=self.company, branch=self.branch, product=product, quantity__gt=0
        ).first()
        self.assertEqual(layer.quantity, Decimal("6"))
        self.assertEqual(layer.unit_cost, Decimal("106"))

    # ٦) STD — المخزون بالتكلفة المعيارية: لا تُمسّ الطبقات ولا المتوسط.
    def test_6_standard_cost_keeps_inventory_at_standard(self):
        product = self._product(method="STD", sku="LC7-STD")
        first = self._receive(product, "10", "100", self.today - datetime.timedelta(days=10))
        stock_before = Stock.objects.get(company=self.company, branch=self.branch, product=product)
        avg_before = stock_before.average_cost

        doc = self._landed(first, "60")
        debits = self._debits(doc.journal_entry)

        # STD: المخزون يبقى بالتكلفة المعيارية، فالتكلفة الإضافية كلها فرق
        # سعر شراء على 5100 — ولا تُرسمل على 1200 ولا تمسّ متوسط الصف.
        self.assertNotIn("1200", debits)
        self.assertEqual(debits.get("5100"), Decimal("60.00"))
        stock_after = Stock.objects.get(company=self.company, branch=self.branch, product=product)
        self.assertEqual(stock_after.average_cost, avg_before)
        self.assertEqual(stock_after.quantity, Decimal("10"))

    # ٧) مستند بتاريخ أقدم من الاستلام — يُوزَّع على المتبقي كما هو.
    def test_7_landed_document_dated_before_the_receipt(self):
        product = self._product()
        first = self._receive(product, "10", "100", self.today - datetime.timedelta(days=5))

        # مستند بتاريخ أقدم من الفاتورة مرفوض صراحةً: تكلفة على بضاعة قبل
        # استلامها ليست تكلفة محملة، وبلا الرفض كانت تُرسمل على مخزون لم
        # يدخل بعد. المطلوب: رفض واضح بلا قيد ولا أثر مخزني.
        with self.assertRaises(ValueError) as ctx:
            self._landed(first, "50", self.today - datetime.timedelta(days=20))
        self.assertIn("قبل تاريخ فاتورة الشراء", str(ctx.exception))
        self.assertFalse(
            LandedCostDocument.objects.filter(purchase_invoice=first, journal_entry__isnull=False).exists()
        )
