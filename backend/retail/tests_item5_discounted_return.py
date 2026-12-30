"""بند ٥ من ورقة القرار: مرتجع على فاتورة مخفّضة.

الورقة اشترطت الإثبات بفاتورة مخفّضة عبر الـAPI قبل اعتبار البند مؤكدًا.
هنا: فاتورة ١٠٠ بخصم بند ١٠ (صافي ٩٠) مرحّلة، ثم مرتجع كامل للكمية
عبر الـAPI — المسجَّل في المرتجع يجب أن يكون ٩٠ لا ١٠٠.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from retail.tests import invoice_fixtures, submit_and_approve_invoice


class DiscountedReturnTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        invoice_fixtures(cls)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _posted_discounted_invoice(self):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": str(datetime.date.today()),
            "lines": [
                {
                    "product": self.product.pk,
                    "quantity": "1",
                    "price": "100",
                    "discount_amount": "10",
                    "tax_rate": "0",
                }
            ],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        self.assertEqual(Decimal(resp.data["total"]), Decimal("90"))
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        line_id = resp.data["lines"][0]["id"]
        return invoice_id, line_id

    def test_return_on_discounted_invoice_credits_the_net_amount(self):
        invoice_id, line_id = self._posted_discounted_invoice()
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "sales_invoice": invoice_id,
            "return_date": str(datetime.date.today()),
            # الشاشة بتبعت سعر بند الفاتورة (١٠٠) بلا خصم — الخصم في بند
            # الفاتورة نفسه. المسجَّل في المرتجع لازم يكون صافي ٩٠.
            "lines": [
                {
                    "product": self.product.pk,
                    "invoice_line": line_id,
                    "quantity": "1",
                    "unit_price": "100",
                }
            ],
        }
        resp = self.client.post("/api/retail/returns/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        print("RETURN_TOTAL", resp.data["total"], "DISCOUNT", resp.data.get("discount_total"))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("90"))
