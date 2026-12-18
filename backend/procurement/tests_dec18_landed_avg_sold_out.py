"""بند M-083 — تكلفة محمّلة على بضاعة بِيعت ثم أُعيد تموينها (AVG).

العيب: AVG كان يقدّر «المتبقي من الفاتورة» برصيد المخزن الحالي، فبضاعة
جديدة استُلمت بعد الفاتورة تُحسب متبقية من كميتها، وتُرسمل التكلفة
الإضافية على البضاعة الجديدة بدل تكلفة مبيعات البضاعة المبيعة.
الآن ما دخل بعد تاريخ الفاتورة يُستبعد، فيذهب النصيب كله إلى 5000.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from procurement.models import LandedCostDocument, LandedCostLine
from procurement.services import post_landed_cost
from procurement.tests import make_company
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from retail.costing import consume_stock, stock_value
from retail.models import Product
from warehouses.models import Warehouse


class LandedCostAvgSoldOutTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.wh = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="WH-SO", name="مخزن", is_default=True
        )
        cls.seq = 0

    def setUp(self):
        self.supplier.refresh_from_db()

    def _invoice(self, product, *, date, quantity="10", number=None):
        self.seq += 1
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number or f"PI-SO-{self.seq}",
            invoice_date=date,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal(quantity),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        return invoice

    def test_landed_cost_on_fully_sold_then_restocked_goes_to_cogs(self):
        product = Product.objects.create(
            company=self.company,
            name="صنف AVG",
            sku="LAS-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="AVG",
            tracking_mode=Product.TrackingMode.NONE,
        )
        first = self._invoice(product, date=self.today - datetime.timedelta(days=10))
        # بيع كل الكمية.
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("10"),
            source_type="test_sale",
            source_id="SO-LC-1",
        )
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh), Decimal("0.00"))
        # إعادة تموين بعد تاريخ الفاتورة الأولى.
        self._invoice(product, date=self.today - datetime.timedelta(days=1))
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh), Decimal("1000.00"))

        doc = LandedCostDocument.objects.create(
            company=self.company,
            branch=self.branch,
            purchase_invoice=first,
            supplier=self.supplier,
            number="LC-SO-1",
            document_date=self.today,
            total_amount=Decimal("100"),
        )
        LandedCostLine.objects.create(document=doc, kind="FREIGHT", description="شحن", amount=Decimal("100"))
        post_landed_cost(doc, user=self.user)

        alloc = doc.allocations.get()
        self.assertEqual(alloc.remaining_quantity, Decimal("0"))
        # لا زيادة على البضاعة الجديدة: قيمتها 1000 كما هي.
        self.assertEqual(stock_value(self.company, self.branch, product, warehouse=self.wh), Decimal("1000.00"))
