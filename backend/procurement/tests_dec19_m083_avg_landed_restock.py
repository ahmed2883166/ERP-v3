"""M-083: تكلفة إضافية على فاتورة AVG بضاعتها بِيعت وأُعيد تموين المخزن.

البضاعة القابلة للتبادل (AVG) تُقدَّر «الباقي من الفاتورة» برصيد المخزن
كله، فبعد بيع بضاعة الفاتورة كلها وإعادة تموين المخزن من فاتورة أخرى
كانت التكلفة الإضافية تُرسمل على البضاعة الجديدة (مدين 1200) بدل أن
تُحمَّل على تكلفة البضاعة المباعة (مدين 5000) — فيرتفع تقييم مخزون لم
يشتريه هذا المستند، وتبقى تكلفة المبيعات ناقصة.

الإصلاح: ما دخل المخزن بعد استلام بند الفاتورة لا يكون بضاعته، فسقف
المتبقي = رصيد المخزن ناقص الكميات الداخلة بعده.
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
from retail.models import Product, Stock, StockMovement
from warehouses.models import Warehouse


class AvgLandedCostAfterRestockTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.wh = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="WH-AVG", name="مخزن", is_default=True
        )
        cls.seq = 0

    def setUp(self):
        self.supplier.refresh_from_db()
        self.wh.refresh_from_db()

    def _product(self):
        return Product.objects.create(
            company=self.company,
            name="صنف AVG",
            sku="AVG-M083",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="AVG",
            tracking_mode=Product.TrackingMode.NONE,
        )

    def _receive(self, product, quantity, unit_cost, day):
        """إذن استلام + فاتورة شراء مرحّلان — بضاعة دخلت المخزن فعلًا."""
        self.seq += 1
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=f"PO-A{self.seq}",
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
            number=f"GRN-A{self.seq}",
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
            number=f"PI-A{self.seq}",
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

    def _landed(self, invoice, amount):
        self.seq += 1
        doc = LandedCostDocument.objects.create(
            company=self.company,
            branch=self.branch,
            purchase_invoice=invoice,
            supplier=self.supplier,
            number=f"LC-A{self.seq}",
            document_date=self.today,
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

    def test_landed_cost_goes_to_cogs_when_the_invoice_goods_were_sold_and_restocked(self):
        product = self._product()
        first = self._receive(product, "10", "100", self.today - datetime.timedelta(days=10))
        # بيع بضاعة الفاتورة كلها.
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            warehouse=self.wh,
            movement_date=self.today - datetime.timedelta(days=8),
            created_by=self.user,
        )
        self.assertFalse(Stock.objects.get(company=self.company, branch=self.branch, product=product).quantity)
        # إعادة تموين المخزن من فاتورة أخرى بسعر مختلف.
        self._receive(product, "10", "120", self.today - datetime.timedelta(days=3))
        value_before = stock_value(self.company, self.branch, product, self.wh)

        doc = self._landed(first, "100")

        debits = self._debits(doc.journal_entry)
        # البضاعة بيعت: التكلفة الإضافية كلها على 5000، ولا شيء على 1200.
        self.assertEqual(debits.get("5000"), Decimal("100.00"))
        self.assertNotIn("1200", debits)
        # وتقييم البضاعة الجديدة لم يتغيّر.
        self.assertEqual(stock_value(self.company, self.branch, product, self.wh), value_before)

    def test_landed_cost_still_capitalises_what_is_actually_on_hand(self):
        """الحالة العادية: البضاعة لسه في المخزن — تُرسمل كما هي."""
        product = self._product()
        first = self._receive(product, "10", "100", self.today - datetime.timedelta(days=10))
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("4"),
            warehouse=self.wh,
            movement_date=self.today - datetime.timedelta(days=8),
            created_by=self.user,
        )
        value_before = stock_value(self.company, self.branch, product, self.wh)

        doc = self._landed(first, "60")

        debits = self._debits(doc.journal_entry)
        # 6 وحدات متبقية × 6 جنيه = 36 على المخزون، و4 مباعة × 6 = 24 على 5000.
        self.assertEqual(debits.get("1200"), Decimal("36.00"))
        self.assertEqual(debits.get("5000"), Decimal("24.00"))
        self.assertGreater(stock_value(self.company, self.branch, product, self.wh), value_before)

    def test_later_receipt_of_another_product_does_not_reduce_the_remaining(self):
        """الكميات الداخلة لصنف آخر لا تخفض متبقي هذا الصنف."""
        product = self._product()
        other = Product.objects.create(
            company=self.company,
            name="صنف آخر",
            sku="AVG-OTHER",
            purchase_price=Decimal("50"),
            sale_price=Decimal("80"),
            cost_method="AVG",
            tracking_mode=Product.TrackingMode.NONE,
        )
        first = self._receive(product, "10", "100", self.today - datetime.timedelta(days=10))
        self._receive(other, "10", "50", self.today - datetime.timedelta(days=3))

        doc = self._landed(first, "100")

        debits = self._debits(doc.journal_entry)
        self.assertEqual(debits.get("1200"), Decimal("100.00"))
        self.assertNotIn("5000", debits)
        self.assertEqual(StockMovement.objects.filter(product=product).count(), 1)
