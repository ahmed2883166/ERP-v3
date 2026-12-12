"""ترقيم مستندات الشراء: المسودة بلا رقم، والرقم عند الترحيل أو أول خروج منها.

قرار المالك (١٢/٢٠٢٦): الرقم يُولَّد عند الترحيل لا عند الإنشاء، والمسودة
تحمل «مسودة #المعرّف»، وبعد الترقيم لا حذف.
"""

from purchasing.models import PurchaseInvoice, PurchaseOrder, SupplierRFQ

from .tests_audit_trail import AuditTrailBase


class PurchasingNumberTests(AuditTrailBase):
    def test_purchase_order_is_unnumbered_until_approved(self):
        order = self.create_order()
        self.assertEqual(PurchaseOrder.objects.get(pk=order["id"]).number, "")
        self.assertEqual(order["number"], f"مسودة #{order['id']}")
        self.approve_order(order["id"])
        self.assertTrue(PurchaseOrder.objects.get(pk=order["id"]).number.startswith("PO-"))

    def test_two_draft_orders_share_the_empty_number(self):
        first = self.create_order()
        second = self.create_order()
        self.assertEqual(first["number"], f"مسودة #{first['id']}")
        self.assertEqual(second["number"], f"مسودة #{second['id']}")
        self.assertEqual(PurchaseOrder.objects.filter(number="").count(), 2)

    def test_purchase_invoice_number_is_assigned_when_posted(self):
        invoice = self.create_invoice()
        self.assertEqual(PurchaseInvoice.objects.get(pk=invoice["id"]).number, "")
        posted = self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertTrue(PurchaseInvoice.objects.get(pk=invoice["id"]).number.startswith("PI-"))

    def test_rfq_number_is_assigned_on_send(self):
        rfq = self.create_rfq()
        self.assertEqual(SupplierRFQ.objects.get(pk=rfq["id"]).number, "")
        sent = self.client.post(f"/api/purchasing/rfqs/{rfq['id']}/send/", {}, format="json")
        self.assertEqual(sent.status_code, 200, sent.content)
        self.assertTrue(SupplierRFQ.objects.get(pk=rfq["id"]).number.startswith("RFQ-"))

    def test_posted_invoice_cannot_be_deleted(self):
        invoice = self.create_invoice()
        self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/", {}, format="json")
        self.assertEqual(self.client.delete(f"/api/purchasing/invoices/{invoice['id']}/").status_code, 400)
        self.assertTrue(PurchaseInvoice.objects.filter(pk=invoice["id"]).exists())

    def test_draft_invoice_can_be_deleted(self):
        invoice = self.create_invoice()
        self.assertEqual(self.client.delete(f"/api/purchasing/invoices/{invoice['id']}/").status_code, 204)
        self.assertFalse(PurchaseInvoice.objects.filter(pk=invoice["id"]).exists())
