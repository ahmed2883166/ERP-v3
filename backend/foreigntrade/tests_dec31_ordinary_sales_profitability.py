"""ربط إيراد فاتورة البيع العادية بربحية الشحنة (٣١ ديسمبر).

الشحنة المستلمة تُرحّل طبقات تكلفة موسومة بها، وأي بيع عادي من مخزونها
يستهلك طبقاتها. قبل هذا الربط كان التقرير يقرأ الكمية المباعة من حركة
المخزون لكن الإيراد والتكلفة من مستندات الشحنة وحدها: بضاعة خرجت بفاتورة
عادية تظهر بلا إيراد وبلا تكلفة، فيقرأ التقرير ربحًا على غير الحقيقة.

الأرقام: شحنة ١٠٠ × ١٠ دولار بسعر ٥٠ + شحن ١٬٠٠٠ = تكلفة وحدة واقعة ٥١٠.
بيع ١٠ وحدات بـ٧٠٠ ⇒ إيراد ٧٬٠٠٠ وتكلفة ٥٬١٠٠ وربح ١٬٩٠٠.
"""

import datetime
from decimal import Decimal

from modules.services import activate_activity
from retail.models import SalesInvoice, StockLayerConsumption

from .services import shipment_profitability
from .tests_dec19_review import ReviewBase


class OrdinarySaleFromShipmentProfitabilityTests(ReviewBase):
    def setUp(self):
        super().setUp()
        activate_activity(self.company, "retail")

    def _post_ordinary_invoice(self, *, quantity="10", unit_price="700"):
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(datetime.date(2026, 12, 20)),
                "payment_method": "CREDIT",
                "lines": [{"product": self.product.pk, "quantity": quantity, "unit_price": unit_price}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return SalesInvoice.objects.get(pk=resp.data["id"])

    def test_ordinary_sale_revenue_and_cost_are_attributed_to_shipment(self):
        shipment = self.received_shipment()
        invoice = self._post_ordinary_invoice()

        report = shipment_profitability(shipment)

        self.assertEqual(report["document_revenue"], "0.00", "البيع العادي ليس من مستندات الشحنة")
        self.assertEqual(report["stock_sales_revenue"], "7000.00", "إيراد البيع العادي يُنسب للشحنة")
        self.assertEqual(report["stock_sales_cogs"], "5100.00", "التكلفة من سجل صرف الطبقات بالقرش")
        self.assertEqual(report["revenue"], "7000.00")
        self.assertEqual(report["cogs"], "5100.00")
        self.assertEqual(report["gross_profit"], "1900.00")
        self.assertEqual(report["stock_sales_quantity"], "10.000")
        self.assertEqual(report["stock_sales_invoices"], 1)

        rows = StockLayerConsumption.objects.filter(source_type="sales_invoice", source_id=invoice.number)
        self.assertEqual(rows.count(), 1, "سطر صرف واحد للطبقة المستهلكة")
        row = rows.get()
        self.assertEqual(row.quantity, Decimal("10.000"))
        self.assertEqual(row.unit_cost, Decimal("510.0000"))
        self.assertEqual(row.layer.source_type, "foreigntrade_shipment")
        self.assertEqual(row.layer.source_id, str(shipment.pk))

    def test_document_sale_is_not_double_counted(self):
        shipment = self.received_shipment()
        self.posted_invoice(shipment)

        report = shipment_profitability(shipment)

        self.assertEqual(report["stock_sales_revenue"], "0.00", "فاتورة الشحنة تُحسب مرة واحدة من مستنداتها")
        self.assertEqual(report["stock_sales_cogs"], "0.00")
        self.assertEqual(report["revenue"], report["document_revenue"])

    def test_return_of_ordinary_sale_reduces_revenue_and_cost(self):
        shipment = self.received_shipment()
        invoice = self._post_ordinary_invoice()
        resp = self.client.post(
            "/api/retail/returns/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "sales_invoice": invoice.pk,
                "return_date": str(datetime.date(2026, 12, 22)),
                "lines": [
                    {
                        "product": self.product.pk,
                        "invoice_line": invoice.lines.first().pk,
                        "quantity": "4",
                        "unit_price": "700",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/returns/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        report = shipment_profitability(shipment)

        self.assertEqual(report["stock_sales_returns"], "2800.00")
        self.assertEqual(report["stock_sales_revenue"], "4200.00")
        self.assertEqual(report["stock_sales_cogs"], "3060.00", "تكلفة المرتجع تُخصم من تكلفة البيع")
