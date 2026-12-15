"""تكلفة المرتجع من التكلفة الأصلية الدقيقة لا متوسط الوحدة المقرّب (البند ٧).

المثال المرجعي: 1000 وحدة تكلفتها الأصلية 100.03 — متوسط الوحدة
المخزَّن 0.1000، فردّ 1000 وحدة بتكلفة 100.00 يضيع 3 قروش.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.costing import receive_stock, stock_value
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine
from retail.services import post_sales_invoice, post_sales_return
from retail.tests import make_company
from warehouses.models import Warehouse


class ReturnExactCostTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="RC1", name="مخزن", is_default=True
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="منتج رخيص",
            sku="RC-1",
            purchase_price=Decimal("0.10003"),
            sale_price=Decimal("1"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1000"),
            unit_cost=Decimal("0.10003"),
            source_type="test",
            source_id="seed-rc-1",
            warehouse=self.warehouse,
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-RC",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1000"),
            unit_price=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        self.invoice = post_sales_invoice(invoice, created_by=self.user)
        self.invoice_line = self.invoice.lines.get()
        # المستند القديم بلا تفصيل طبقات: المصدر الوحيد للتكلفة هو
        # cogs_amount (100.03) لا متوسط الوحدة (0.1000).
        self.invoice_line.layer_breakdown = []
        self.invoice_line.save(update_fields=["layer_breakdown"])
        self.assertGreater(self.invoice_line.cogs_amount, Decimal("0"))

    def _return(self, quantity, number="SR-RC1"):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice,
            number=number,
            return_date=datetime.date.today(),
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.product,
            invoice_line=self.invoice_line,
            quantity=Decimal(str(quantity)),
            unit_price=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        return post_sales_return(ret, created_by=self.user)

    def test_full_return_uses_exact_invoice_cost(self):
        """رد 1000 وحدة: التكلفة 100.03 لا 100.00."""
        expected = self.invoice_line.cogs_amount
        self.assertEqual(expected, Decimal("100.03"))
        sales_return = self._return(1000)
        line = sales_return.lines.get()
        self.assertEqual(line.cogs_amount, expected)
        self.assertEqual(
            sum((row.cogs_amount for row in sales_return.lines.all()), Decimal("0")), expected
        )

    def test_partial_return_uses_proportional_exact_cost(self):
        """رد 500 وحدة: نصيبها من التكلفة الأصلية بالضبط (تنصيفها)."""
        expected = (self.invoice_line.cogs_amount / 2).quantize(Decimal("0.01"))
        sales_return = self._return(500)
        self.assertEqual(sales_return.lines.get().cogs_amount, expected)

    def test_returned_stock_value_matches_exact_cost(self):
        """قيمة المخزون العائدة تساوي تكلفة المرتجع بالقرش."""
        before = stock_value(self.company, self.branch, self.product, warehouse=self.warehouse)
        sales_return = self._return(1000)
        after = stock_value(self.company, self.branch, self.product, warehouse=self.warehouse)
        self.assertEqual(after - before, sales_return.lines.get().cogs_amount)
