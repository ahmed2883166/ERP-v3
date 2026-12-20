"""بند ٢٣٥ — ربحية السيارة بعملة أجنبية تُحوَّل بسعر ترحيل الفاتورة.

إجمالي بند البيع بعملة الفاتورة، وتكلفة السيارة بالعملة الأساسية؛ طرحهما
كما هما كان يعطي ربحًا سالبًا (‎−68,000) بدل الربح الحقيقي (20,000).
"""

import datetime
from decimal import Decimal

from core.models import Currency
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import post_sales_invoice

from .services import vehicle_profitability
from .tests_cartrade import CartradeTests


class VehicleForeignCurrencyProfitTests(CartradeTests):
    def test_the_sale_price_is_converted_at_the_posting_rate(self):
        usd = Currency.objects.create(code="USD", name_ar="دولار", symbol="$")
        vehicle = self.vehicle("FX-1")
        self.assertEqual(Decimal(str(vehicle.total_cost)), Decimal("500000.00"))

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-FX-CAR",
            invoice_date=datetime.date(2026, 1, 10),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            currency=usd,
            exchange_rate=Decimal("50"),
        )
        service_product = Product.objects.create(
            company=self.company, name="بند بيع بعملة أجنبية", sku="FX-SALE", is_service=True
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=service_product,
            quantity=Decimal("1"),
            unit_price=Decimal("1000"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        vehicle.sale_invoice_line = line
        vehicle.save(update_fields=["sale_invoice_line"])

        row = vehicle_profitability(self.company)[0]
        # 1,000 × 50 = 50,000 مقابل تكلفة 500,000 ⇒ −450,000.
        # بلا تحويل كان الربح 1,000 − 500,000 = −499,000 (عملة خام).
        self.assertEqual(Decimal(row["sale_price"]), Decimal("50000.00"))
        self.assertEqual(Decimal(row["profit"]), Decimal("-450000.00"))
