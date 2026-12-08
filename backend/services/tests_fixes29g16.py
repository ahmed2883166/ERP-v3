"""fixes29 G16: بنود فاتورة الخدمات لا تصطدم بقيد (فاتورة، منتج)."""

from decimal import Decimal

from retail.models import Product

from .tests import ServicesBase


class ServiceInvoiceAggregationTests(ServicesBase):
    def test_mixed_tax_rates_get_one_line_per_rate(self):
        product = self.make_product(sku="PART-TAX")
        Product.objects.filter(pk=product.pk).update(tax_rate=Decimal("0"))
        order = self.make_order(amount="500", tax_rate="14")
        self.add_material(order["id"], product, quantity="2")
        self.run_order_to_done(order["id"])

        resp = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [order["id"]], "invoice_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = resp.data
        self.assertEqual(invoice["subtotal"], "660.00")
        self.assertEqual(invoice["tax_total"], "70.00")
        self.assertEqual(invoice["total"], "730.00")
        self.assertEqual(len(invoice["lines"]), 2)
        by_rate = {line["tax_rate"]: line for line in invoice["lines"]}
        self.assertEqual(by_rate["14.00"]["line_total"], "500.00")
        self.assertEqual(by_rate["0.00"]["line_total"], "160.00")
        self.assertNotEqual(by_rate["14.00"]["product"], by_rate["0.00"]["product"])

    def test_multiple_orders_same_rate_aggregate_to_one_line(self):
        first = self.make_order(title="أمر أول", amount="500")
        second = self.make_order(title="أمر ثانٍ", amount="250")
        self.run_order_to_done(first["id"])
        self.run_order_to_done(second["id"])

        resp = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [first["id"], second["id"]], "invoice_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["total"], "750.00")
        self.assertEqual(len(resp.data["lines"]), 1)
        self.assertEqual(resp.data["lines"][0]["line_total"], "750.00")
        self.assertIn("أمر أول", resp.data["lines"][0]["description"])
        self.assertIn("أمر ثانٍ", resp.data["lines"][0]["description"])
