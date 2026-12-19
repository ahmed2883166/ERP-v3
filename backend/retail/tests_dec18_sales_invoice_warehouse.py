"""بند وكيل C — مخزن الصرف على فاتورة البيع (قرار ١٨/١٢/٢٠٢٦).

حقل اختياري: بلا تحديد يُصرف من المخزن الافتراضي (السلوك القائم).
بتحديده يخرج الصنف وتكلفته من هذا المخزن وحده، ويُرفض الترحيل إن لم
يكفِ رصيده — برسالة تسمّي المخزن، بلا سحب صامت من مخزن آخر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock
from retail.services import post_sales_invoice
from retail.tests import make_company
from warehouses.models import Warehouse


class SalesInvoiceWarehouseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.w1 = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="W1", name="الافتراضي", is_default=True
        )
        cls.w2 = Warehouse.objects.create(company=cls.company, branch=cls.branch, code="W2", name="الثاني")
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="INV-WH-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="inv-wh-recv-w1",
            warehouse=cls.w1,
        )
        cls._seq = 0

    def setUp(self):
        self.product.refresh_from_db()
        self.customer.refresh_from_db()

    def _invoice(self, quantity="5", warehouse=None):
        self._seq += 1
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            warehouse=warehouse,
            number=f"INV-WH-{self._seq}",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(quantity),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return invoice

    def _quantity(self, warehouse):
        row = Stock.objects.filter(branch=self.branch, warehouse=warehouse, product=self.product).first()
        return row.quantity if row is not None else Decimal("0")

    def test_invoice_without_warehouse_keeps_using_the_default(self):
        post_sales_invoice(self._invoice("5"), created_by=self.user)

        self.assertEqual(self._quantity(self.w1), Decimal("5.000"))
        self.assertEqual(self._quantity(self.w2), Decimal("0.000"))

    def test_invoice_with_insufficient_warehouse_stock_is_rejected_naming_it(self):
        invoice = self._invoice("5", warehouse=self.w2)

        with self.assertRaisesMessage(ValueError, "W2"):
            post_sales_invoice(invoice, created_by=self.user)

        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.APPROVED)
        self.assertEqual(self._quantity(self.w1), Decimal("10.000"))
        self.assertEqual(self._quantity(self.w2), Decimal("0.000"))

    def test_invoice_with_warehouse_stock_consumes_from_that_warehouse(self):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("4"),
            unit_cost=Decimal("60"),
            source_type="test",
            source_id="inv-wh-recv-w2",
            warehouse=self.w2,
        )

        post_sales_invoice(self._invoice("4", warehouse=self.w2), created_by=self.user)

        self.assertEqual(self._quantity(self.w1), Decimal("10.000"))
        self.assertEqual(self._quantity(self.w2), Decimal("0.000"))

    def test_warehouse_of_another_branch_is_rejected(self):
        from core.models import Branch

        other_branch = Branch.objects.create(company=self.company, name="فرع آخر")
        foreign = Warehouse.objects.create(company=self.company, branch=other_branch, code="W9", name="خارجي")
        invoice = self._invoice("1", warehouse=foreign)

        with self.assertRaisesMessage(ValueError, "لا يتبع فرع الفاتورة"):
            post_sales_invoice(invoice, created_by=self.user)
