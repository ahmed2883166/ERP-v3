"""مستحقات شركات الشحن: صافي خصم المنبع (لا إجمالي الفاتورة)."""

from decimal import Decimal

from logistics.services import logistics_reports
from logistics.tests import LogisticsBase


class ShipperReceivablesWhtTests(LogisticsBase):
    def _invoice_10000_with_wht_1pct(self):
        self.route_price(price="10000")
        wb = self.waybill(client_price="10000", owner_price="9000")
        self.deliver(wb["id"])
        resp = self.client.post(
            "/api/logistics/waybills/create-invoice/",
            {"waybill_ids": [wb["id"]]},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = resp.data
        self.assertEqual(Decimal(invoice["total"]), Decimal("10000.00"))
        resp = self.client.patch(f"/api/retail/invoices/{invoice['id']}/", {"wht_rate": "1"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["wht_amount"]), Decimal("100.00"))
        self.post_invoice(invoice["id"])
        return invoice["id"]

    def _row(self):
        rows = logistics_reports(self.company)["shipper_receivables"]
        self.assertEqual(len(rows), 1, rows)
        return rows[0]

    def test_outstanding_is_net_of_wht(self):
        # فاتورة 10000، خصم منبع 100، بلا تحصيل → المستحق الحقيقي
        # 9900 (لا 10000)، ويطابق رصيد 1100.
        self._invoice_10000_with_wht_1pct()
        self.assertEqual(self.gl("1100"), Decimal("9900.00"))
        row = self._row()
        self.assertEqual(row["invoiced"], "9900.00")
        self.assertEqual(row["collected"], "0.00")
        self.assertEqual(row["outstanding"], "9900.00")

    def test_partial_payment_after_wht(self):
        # تحصيل جزئي 4000 من صافي 9900 → متبقٍّ 5900 = رصيد 1100.
        invoice_id = self._invoice_10000_with_wht_1pct()
        resp = self.client.post(
            "/api/retail/customer-receipts/",
            {
                "branch": self.branch.pk,
                "customer": self.shipper.pk,
                "treasury_account": self.treasury.pk,
                "receipt_date": str(self.today),
                "amount": "4000",
                "allocations_input": [{"invoice": invoice_id, "amount": "4000"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.gl("1100"), Decimal("5900.00"))
        row = self._row()
        self.assertEqual(row["invoiced"], "9900.00")
        self.assertEqual(row["collected"], "4000.00")
        self.assertEqual(row["outstanding"], "5900.00")
