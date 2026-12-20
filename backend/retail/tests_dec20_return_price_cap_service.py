"""سقف سعر الوحدة في مرتجع البيع داخل الخدمة لا السيريالايزر وحده (بند ٨).

السقف كان في `retail/serializers.py` فقط: طلب الـAPI يُرفض، لكن استدعاء
`post_sales_return` مباشرة (استيراد، مسار داخلي، أكشن آخر) كان يمرّر
سعرًا أعلى من سعر بند الفاتورة الأصلية فيُردّ نقدًا أكثر مما بيع —
خصوصًا حين تحمل الفاتورة بنودًا أخرى.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine
from retail.services import post_sales_invoice, post_sales_return
from retail.tests import make_company
from warehouses.models import Warehouse


class ReturnPriceCapServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.today = datetime.date.today()
        cls.product_a = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="CAP-A",
            purchase_price=Decimal("60"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        cls.product_b = Product.objects.create(
            company=cls.company,
            name="صنف ب",
            sku="CAP-B",
            purchase_price=Decimal("60"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="CAP", name="مخزن السقف", is_default=True
        )
        for product in (cls.product_a, cls.product_b):
            receive_stock(
                company=cls.company,
                branch=cls.branch,
                product=product,
                quantity=Decimal("10"),
                unit_cost=Decimal("60"),
                warehouse=cls.warehouse,
                movement_date=cls.today,
            )
        cls.invoice = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            invoice_date=cls.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        cls.line_a = SalesInvoiceLine.objects.create(
            invoice=cls.invoice,
            product=cls.product_a,
            quantity=Decimal("10"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        cls.line_b = SalesInvoiceLine.objects.create(
            invoice=cls.invoice,
            product=cls.product_b,
            quantity=Decimal("10"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(cls.invoice, created_by=cls.user)

    def _return_with_price(self, unit_price):
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice,
            return_date=self.today,
            status=SalesReturn.Status.DRAFT,
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            product=self.product_a,
            invoice_line=self.line_a,
            quantity=Decimal("1"),
            unit_price=Decimal(unit_price),
            tax_rate=Decimal("0"),
        )
        return sales_return

    def test_service_refuses_price_above_invoice_line(self):
        # سعر ١٠٠٠ على بند بِيع بـ١٠٠: قيمة المرتجع ١٠٠٠ أقل من إجمالي
        # الفاتورة (٢٠٠٠)، فسقف المستند ما بيمسكهاش — السقف على سعر الوحدة.
        sales_return = self._return_with_price("1000")

        with self.assertRaisesMessage(ValueError, "لا يُردّ أكثر مما بيع"):
            post_sales_return(sales_return, created_by=self.user)

    def test_service_accepts_price_at_or_below_invoice_line(self):
        sales_return = self._return_with_price("100")

        post_sales_return(sales_return, created_by=self.user)

        sales_return.refresh_from_db()
        self.assertEqual(sales_return.status, SalesReturn.Status.POSTED)
