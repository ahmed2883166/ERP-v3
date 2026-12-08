"""fixes28 G3: فاتورة بوالص متعددة بنسب ضريبة مختلفة."""

from decimal import Decimal

from .tests import LogisticsBase


class MixedTaxWaybillInvoiceTests(LogisticsBase):
    def test_invoice_aggregates_waybills_with_mixed_tax_rates(self):
        self.route_price(price="10000")
        first = self.waybill(tax_rate="0")
        second = self.waybill(owner=self.owner2.pk, vehicle=None, driver=None, owner_price="8500", tax_rate="14")
        for wb in (first, second):
            self.deliver(wb["id"])
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [first["id"], second["id"]]},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(len(resp.data["lines"]), 2)
        self.assertEqual(Decimal(resp.data["subtotal"]), Decimal("20000.00"))
        self.assertEqual(Decimal(resp.data["tax_total"]), Decimal("1400.00"))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("21400.00"))
