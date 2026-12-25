"""بند ٤٤ (متوسط باقٍ) — حركات مخزون البيع بلا `movement_date`.

السيناريو من التقرير النهائي لإعادة الفحص (رأس e54aa31d، 2026-12-24):
بيع بتاريخ 2021-03-01 حركته المخزنية بلا `movement_date` في تجزئة ونقل
ومقاولات وخدمات وخارجي، فتقارير المخزون «حتى تاريخ» تقرأ البيع بتاريخ
لحظة الترحيل لا تاريخ الفاتورة، فلا تراه في موضعه.

الإصلاح: حركة البيع تُسجَّل بتاريخ الفاتورة مثل المرتجع والتسوية
والافتتاحي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.models import Customer
from purchasing.tests import make_company
from reports.services import stock_report
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock, StockMovement
from retail.services import approve_sales_invoice, post_sales_invoice, submit_sales_invoice
from retail.tests import make_approver

D = Decimal
SALE_DATE = datetime.date(2026, 3, 1)


class SaleStockMovementDateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        self.customer = Customer.objects.create(company=self.company, name="عميل تاريخ الحركة")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف تاريخ الحركة",
            sku="MD-44",
            purchase_price=D("500"),
            sale_price=D("1000"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=D("10"))

    def _sell(self, qty="2"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-MD-1",
            invoice_date=SALE_DATE,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=D(qty),
            unit_price=D("1000"),
            tax_rate=D("0"),
        )
        submit_sales_invoice(invoice, user=self.user)
        approve_sales_invoice(invoice, user=self.approver)
        post_sales_invoice(invoice, created_by=self.user)
        return invoice

    def test_sale_movement_carries_the_invoice_date(self):
        self._sell()
        movement = StockMovement.objects.get(
            company=self.company,
            kind=StockMovement.Kind.SALE,
            source_type="sales_invoice",
        )
        self.assertEqual(movement.movement_date, SALE_DATE)

    def test_stock_report_as_of_the_invoice_month_sees_the_sale(self):
        self._sell()
        # تقرير 31 مارس 2026: البيع واقع في 1 مارس، فيجب أن يظهر مصروفًا.
        report = stock_report(self.company, self.branch.pk, as_of=datetime.date(2026, 3, 31))
        quantities = {row["product_id"]: D(str(row["quantity"])) for row in report["rows"]}
        self.assertEqual(quantities[self.product.pk], D("8"))
