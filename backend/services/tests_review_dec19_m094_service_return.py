"""M-094 — مرتجع خدمة جزئي بالقيمة لا بالكمية.

بند فاتورة الخدمة يُجمَّع بكمية ١ ومبلغ كلي (أجرة + خامات على نسبة ضريبة
واحدة)، فسقف الكمية على بند الفاتورة كان يجعل أول مرتجع جزئي يستهلك
السقف كله ويرفض الثاني: مرتجع ٣٠٠ ثم ٢٠٠ على بند ٥٠٠ كان الثاني يُرفض
رغم أن قيمته أقل من المتبقي. الخدمة تُردّ بالمال، فالسقف قيمة البند.
"""

from decimal import Decimal

from retail.models import SalesInvoice

from .tests import ServicesBase


class ServiceReturnByValueTests(ServicesBase):
    def setUp(self):
        super().setUp()
        order = self.make_order(amount="500", tax_rate="0")
        self.run_order_to_done(order["id"], actual_hours="2")
        resp = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [order["id"]], "invoice_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.invoice_id = resp.data["id"]
        self.post_sales_invoice(self.invoice_id)
        self.invoice = SalesInvoice.objects.get(pk=self.invoice_id)
        self.invoice_line = self.invoice.lines.first()
        # بند الخدمة المجمّع: كمية ١ ومبلغ ٥٠٠.
        self.assertEqual(self.invoice_line.quantity, Decimal("1.000"))
        self.assertEqual(self.invoice_line.unit_price, Decimal("500.00"))

    def _return(self, unit_price, quantity="1"):
        resp = self.client.post(
            "/api/retail/returns/",
            {
                "sales_invoice": self.invoice_id,
                "customer": self.customer.pk,
                "branch": self.branch.pk,
                "return_date": str(self.today),
                "lines": [
                    {
                        "product": self.invoice_line.product_id,
                        "invoice_line": self.invoice_line.pk,
                        "quantity": quantity,
                        "unit_price": str(unit_price),
                    }
                ],
            },
            format="json",
        )
        return resp

    def test_two_partial_returns_by_value_are_allowed(self):
        first = self._return("300")
        self.assertEqual(first.status_code, 201, first.content)
        posted = self.client.post(f"/api/retail/returns/{first.data['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)

        # ٣٠٠ + ٢٠٠ = ٥٠٠ = قيمة البند: المرتجع الثاني يجب أن يمرّ.
        second = self._return("200")
        self.assertEqual(second.status_code, 201, second.content)
        posted = self.client.post(f"/api/retail/returns/{second.data['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)

    def test_return_above_remaining_value_is_refused(self):
        first = self._return("300")
        self.assertEqual(first.status_code, 201, first.content)
        self.client.post(f"/api/retail/returns/{first.data['id']}/post/", {}, format="json")

        # ٣٠٠ + ٣٠٠ = ٦٠٠ > ٥٠٠: يجب أن يُرفض.
        second = self._return("300")
        self.assertEqual(second.status_code, 201, second.content)
        posted = self.client.post(f"/api/retail/returns/{second.data['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 400, posted.content)
