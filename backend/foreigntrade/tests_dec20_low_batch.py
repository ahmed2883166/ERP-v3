"""FT-10 (منخفض): قائمة بيع الشحنة كانت تعرض إجمالي الفاتورة بلا عملة.

شحنة بالدولار تُقرأ ٢٨٬٠٠٠ كأنها جنيه. الرد بقى يحمل عملة الفاتورة
وسعر الصرف وإجمالي العملة الأجنبية.
"""

from decimal import Decimal

from core.models import Currency
from warehouses.models import Warehouse

from .services import create_invoice_from_shipment, receive_shipment
from .tests import TradeBase


class ShipmentSaleCurrencyTests(TradeBase):
    def setUp(self):
        super().setUp()
        self.warehouse = Warehouse.objects.create(company=self.company, branch=self.branch, code="WH1", name="مخزن")
        self.shipment = self.make_shipment()
        self.shipment.warehouse = self.warehouse
        self.shipment.save(update_fields=["warehouse"])
        self.received = receive_shipment(self.shipment.pk, company=self.company, actor=self.admin)
        self.line = self.received.lines.get()
        self.usd = Currency.objects.create(code="USD", name_ar="دولار", name_en="Dollar", symbol="$")

    def _invoice(self):
        return create_invoice_from_shipment(
            self.received.pk,
            company=self.company,
            lines=[{"shipment_line": self.line.pk, "quantity": "10", "unit_price": "700"}],
            customer=self.customer,
            actor=self.admin,
            currency=self.usd.pk,
            exchange_rate="50",
        )

    def test_sales_list_shows_invoice_currency_and_rate(self):
        self._invoice()
        resp = self.client.get(f"/api/foreigntrade/shipments/{self.received.pk}/sales/")
        self.assertEqual(resp.status_code, 200, resp.content)
        row = resp.data[0]
        self.assertEqual(row["invoice_currency"], "USD")
        self.assertEqual(Decimal(row["invoice_exchange_rate"]), Decimal("50"))
        self.assertGreater(Decimal(row["invoice_total_fc"]), Decimal("0"))

    def test_company_currency_when_invoice_has_none(self):
        create_invoice_from_shipment(
            self.received.pk,
            company=self.company,
            lines=[{"shipment_line": self.line.pk, "quantity": "5", "unit_price": "700"}],
            customer=self.customer,
            actor=self.admin,
        )
        resp = self.client.get(f"/api/foreigntrade/shipments/{self.received.pk}/sales/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data[0]["invoice_currency"], self.company.currency.code)
