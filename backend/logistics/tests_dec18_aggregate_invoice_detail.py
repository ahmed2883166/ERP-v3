"""فاتورة البوالص المجمعة تحفظ تفصيل كل بوليصة ومندوبها ولا تُعلّم مسودة (M-071)."""

from logistics.models import Waybill

from .tests import LogisticsBase


class AggregateInvoiceDetailTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.route_price(price="10000")

    def _delivered(self, description):
        wb = self.waybill(cargo_description=description, client_price="10000", owner_price="9000")
        self.deliver(wb["id"])
        return wb["id"]

    def _invoice(self, ids):
        return self.client.post("/api/logistics/waybills/create-invoice/", {"waybill_ids": ids}, format="json")

    def test_invoice_notes_keep_each_waybill_and_its_delegate(self):
        first = self._delivered("بضاعة أولى")
        second = self._delivered("بضاعة ثانية")
        resp = self._invoice([first, second])
        self.assertEqual(resp.status_code, 201, resp.content)
        notes = resp.data["notes"]
        for wb_id in (first, second):
            number = Waybill.objects.get(pk=wb_id).number
            self.assertIn(number, notes)
        self.assertIn("مندوب:", notes)
        self.assertIn("قيمة النقل", notes)

    def test_draft_invoice_does_not_mark_the_waybill_invoiced(self):
        wb_id = self._delivered("بضاعة")
        resp = self._invoice([wb_id])
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["status"], "DRAFT")
        waybill = Waybill.objects.get(pk=wb_id)
        self.assertIsNotNone(waybill.sales_invoice_id)
        self.assertEqual(waybill.status, Waybill.Status.DELIVERED)

    def test_posting_the_invoice_marks_the_waybill_invoiced(self):
        wb_id = self._delivered("بضاعة")
        resp = self._invoice([wb_id])
        invoice_id = resp.data["id"]
        self.post_invoice(invoice_id)
        self.assertEqual(Waybill.objects.get(pk=wb_id).status, Waybill.Status.INVOICED)

    def test_reversing_the_invoice_returns_the_waybill_to_delivered(self):
        wb_id = self._delivered("بضاعة")
        resp = self._invoice([wb_id])
        invoice_id = resp.data["id"]
        self.post_invoice(invoice_id)
        self.assertEqual(Waybill.objects.get(pk=wb_id).status, Waybill.Status.INVOICED)
        reverse = self.client.post(f"/api/retail/invoices/{invoice_id}/reverse/", {"reason": "خطأ"}, format="json")
        self.assertIn(reverse.status_code, (200, 201), reverse.content)
        self.assertEqual(Waybill.objects.get(pk=wb_id).status, Waybill.Status.DELIVERED)

    def test_reversing_the_invoice_clears_the_link_so_it_can_be_invoiced_again(self):
        wb_id = self._delivered("بضاعة")
        resp = self._invoice([wb_id])
        invoice_id = resp.data["id"]
        self.post_invoice(invoice_id)
        self.client.post(f"/api/retail/invoices/{invoice_id}/reverse/", {"reason": "خطأ"}, format="json")
        waybill = Waybill.objects.get(pk=wb_id)
        self.assertIsNone(waybill.sales_invoice_id)
        self.assertIsNone(waybill.invoiced_at)
        self.assertEqual(waybill.status, Waybill.Status.DELIVERED)
        again = self._invoice([wb_id])
        self.assertEqual(again.status_code, 201, again.content)

    def test_notes_use_the_linked_delegate_name_when_the_text_field_is_empty(self):
        wb_id = self._delivered("بضاعة")
        Waybill.objects.filter(pk=wb_id).update(delegate_name="")
        resp = self._invoice([wb_id])
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIn("مندوب: مندوب الشركة الأولى", resp.data["notes"])
