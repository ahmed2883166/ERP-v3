"""ترقيم المستندات: المسودة بلا رقم، والرقم يُمنح عند الترحيل.

قرار المالك (١٢/٢٠٢٦): الرقم يُولَّد عند الترحيل (أو أول خروج من
المسودة)، لا عند الإنشاء؛ المسودات تُحذف بحرية؛ بعد الترحيل لا حذف؛
ولا ترحيل بتاريخ أقدم من آخر مستند مُرقَّم من النوع نفسه.
"""

from decimal import Decimal

from retail.models import SalesInvoice, SalesOrder, SalesQuotation

from .tests_bundle_b import BundleBBase


class DraftNumberTests(BundleBBase):
    def _invoice(self, invoice_date=None, quantity="1"):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": invoice_date or self.today,
            "lines": [{"product": self.product.pk, "quantity": quantity, "price": "100"}],
        }
        return self.client.post("/api/retail/invoices/", body, format="json")

    def test_draft_has_no_number_and_shows_placeholder(self):
        resp = self._invoice()
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.number, "")
        self.assertEqual(resp.data["number"], f"مسودة #{invoice.pk}")

    def test_two_drafts_share_the_empty_number(self):
        first, second = self._invoice(), self._invoice()
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(second.status_code, 201, second.content)
        self.assertEqual(SalesInvoice.objects.filter(number="").count(), 2)

    def test_number_is_assigned_when_posted(self):
        resp = self._invoice()
        invoice_id = resp.data["id"]
        self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")
        self.client.force_authenticate(user=self.approver)
        self.client.post(f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        posted = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual(posted.data["number"], "INV-00001")

    def test_posting_an_older_date_than_the_last_numbered_is_refused(self):
        today = self._invoice()
        self.client.post(f"/api/retail/invoices/{today.data['id']}/submit/", {}, format="json")
        self.client.force_authenticate(user=self.approver)
        self.client.post(f"/api/retail/invoices/{today.data['id']}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(
            self.client.post(f"/api/retail/invoices/{today.data['id']}/post/", {}, format="json").status_code, 200
        )
        older = self._invoice(invoice_date="2020-01-01")
        self.client.post(f"/api/retail/invoices/{older.data['id']}/submit/", {}, format="json")
        self.client.force_authenticate(user=self.approver)
        self.client.post(f"/api/retail/invoices/{older.data['id']}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{older.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("أقدم تاريخ مسموح", str(resp.data["detail"]))
        self.assertEqual(SalesInvoice.objects.get(pk=older.data["id"]).number, "")

    def test_posted_invoice_cannot_be_deleted(self):
        resp = self._invoice()
        invoice_id = resp.data["id"]
        self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")
        self.client.force_authenticate(user=self.approver)
        self.client.post(f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(self.client.delete(f"/api/retail/invoices/{invoice_id}/").status_code, 400)
        self.assertTrue(SalesInvoice.objects.filter(pk=invoice_id).exists())

    def test_draft_can_be_deleted(self):
        resp = self._invoice()
        self.assertEqual(self.client.delete(f"/api/retail/invoices/{resp.data['id']}/").status_code, 204)
        self.assertFalse(SalesInvoice.objects.filter(pk=resp.data["id"]).exists())


class WorkflowDocumentNumberTests(BundleBBase):
    """المستندات بلا ترحيل: الرقم عند أول خروج من المسودة."""

    def _quotation(self):
        return self.client.post(
            "/api/retail/quotations/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "quotation_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "100", "tax_rate": "0"}],
            },
            format="json",
        )

    def test_quotation_number_is_assigned_on_send(self):
        resp = self._quotation()
        self.assertEqual(resp.status_code, 201, resp.content)
        quotation = SalesQuotation.objects.get(pk=resp.data["id"])
        self.assertEqual(quotation.number, "")
        sent = self.client.post(f"/api/retail/quotations/{quotation.pk}/send/", {}, format="json")
        self.assertEqual(sent.status_code, 200, sent.content)
        quotation.refresh_from_db()
        self.assertEqual(quotation.number, "QUOT-00001")

    def test_order_number_is_assigned_on_confirm(self):
        resp = self.client.post(
            "/api/retail/orders/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "order_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order = SalesOrder.objects.get(pk=resp.data["id"])
        self.assertEqual(order.number, "")
        confirmed = self.client.post(f"/api/retail/orders/{order.pk}/confirm/", {}, format="json")
        self.assertEqual(confirmed.status_code, 200, confirmed.content)
        order.refresh_from_db()
        self.assertEqual(order.number, "SO-00001")
        self.assertEqual(Decimal(order.total), Decimal("100"))
