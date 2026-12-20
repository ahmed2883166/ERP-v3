"""ربحية الصنف بعملة الأساسي لا بعملة الفاتورة (بند ١٨٩).

`sales_by_product` كان يجمع `line_total` كما هو: سطر فاتورة بالدولار
(٢٠٠٠ دولار) يُجمع مع تكلفته بالجنيه (٤٠٬٠٠٠) فيظهر ربح سالب وهمي،
وسطر فاتورة بالجنيه بجانبه يجعل الرقم خلطًا بلا معنى. الإيراد الآن
يُحوَّل بسعر صرف المستند، وخصم المستند يُحوَّل مثله.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.services import get_or_create_currency
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine
from retail.services import post_sales_invoice
from retail.tests import make_company
from reports.services import sales_by_product
from warehouses.models import Warehouse


class SalesByProductCurrencyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.usd = get_or_create_currency("USD")
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل تصدير", opening_balance=0)
        cls.today = datetime.date.today()
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="FX-P", name="مخزن التصدير", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="بضاعة تصدير",
            sku="FX-1",
            purchase_price=Decimal("1000"),
            sale_price=Decimal("1500"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("1000"),
            warehouse=cls.warehouse,
            movement_date=cls.today,
        )
        # فاتورة بالدولار: ٢ × ١٠٠٠ دولار بسعر ٥٠ ⇒ ١٠٠٬٠٠٠ جنيه،
        # وتكلفتها ٢ × ١٠٠٠ = ٢٠٠٠ جنيه.
        invoice = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            invoice_date=cls.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            currency=cls.usd,
            exchange_rate=Decimal("50"),
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=cls.product,
            quantity=Decimal("2"),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=cls.user)

    def test_revenue_is_reported_in_base_currency(self):
        report = sales_by_product(self.company, self.today, self.today)
        row = report["rows"][0]

        self.assertEqual(Decimal(row["revenue"]), Decimal("100000.00"), "٢٠٠٠ دولار × ٥٠ = ١٠٠٬٠٠٠ جنيه")
        self.assertEqual(Decimal(row["cogs"]), Decimal("2000.00"))
        self.assertEqual(Decimal(row["gross_profit"]), Decimal("98000.00"))
        self.assertEqual(Decimal(report["total_revenue"]), Decimal("100000.00"))

    def test_foreign_currency_return_reduces_revenue_in_base(self):
        invoice = SalesInvoice.objects.filter(company=self.company).latest("pk")
        sales_return = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=self.today,
            status=SalesReturn.Status.POSTED,
            exchange_rate=Decimal("50"),
            subtotal=Decimal("1000"),
            total=Decimal("1000"),
        )
        SalesReturnLine.objects.create(
            sales_return=sales_return,
            product=self.product,
            invoice_line=invoice.lines.get(),
            quantity=Decimal("1"),
            unit_price=Decimal("1000"),
            line_total=Decimal("1000"),
            tax_rate=Decimal("0"),
        )

        report = sales_by_product(self.company, self.today, self.today)
        row = report["rows"][0]

        # ١٠٠٬٠٠٠ إيراد − ١٠٠٠ دولار (٥٠٬٠٠٠ جنيه) مرتجع.
        self.assertEqual(Decimal(row["revenue"]), Decimal("50000.00"))
        self.assertEqual(Decimal(report["total_revenue"]), Decimal("50000.00"))
