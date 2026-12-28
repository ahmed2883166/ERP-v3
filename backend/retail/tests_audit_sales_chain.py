"""سجل التدقيق لسلسلة البيع: عرض سعر ← أمر بيع ← فاتورة، ومرتجع المبيعات."""

from decimal import Decimal

from audit.models import AuditLog
from retail.models import SalesInvoice, SalesOrder, SalesQuotation, SalesReturn

from .tests_bundle_b import BundleBBase


class SalesChainAuditTests(BundleBBase):
    def _events(self, resource_type, object_id=None):
        qs = AuditLog.objects.filter(company=self.company, resource_type=resource_type)
        if object_id is not None:
            qs = qs.filter(object_id=object_id)
        return list(qs.order_by("pk"))

    def _quotation_body(self, qty="3", price="100", notes=""):
        return {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "quotation_date": self.today,
            "valid_until": self.today,
            "notes": notes,
            "lines": [{"product": self.product.pk, "quantity": qty, "unit_price": price, "tax_rate": "0"}],
        }

    def test_quotation_full_cycle_is_audited(self):
        resp = self.client.post("/api/retail/quotations/", self._quotation_body(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        qid = resp.data["id"]
        events = self._events("sales_quotation", qid)
        self.assertEqual([e.action for e in events], ["create"])
        created = events[0]
        self.assertEqual(created.user, self.user)
        self.assertEqual(created.label, resp.data["number"])
        self.assertEqual(created.details["snapshot"]["status"], "DRAFT")
        self.assertEqual(len(created.details["snapshot"]["audit_lines"]), 1)

        # تعديل: السعر والملاحظات — قديم ← جديد.
        resp = self.client.patch(
            f"/api/retail/quotations/{qid}/",
            {**self._quotation_body(price="120", notes="خصم خاص")},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        update = self._events("sales_quotation", qid)[-1]
        self.assertEqual(update.action, "update")
        fields = {c["field"]: c for c in update.details["changes"]}
        self.assertEqual(fields["notes"]["old"], "")
        self.assertEqual(fields["notes"]["new"], "خصم خاص")
        self.assertIn("audit_lines", fields)
        self.assertEqual(fields["audit_lines"]["old"][0]["unit_price"], "100.00")
        self.assertEqual(fields["audit_lines"]["old"][0]["product"], self.product.pk)
        self.assertEqual(fields["audit_lines"]["new"][0]["unit_price"], "120.00")
        self.assertEqual(fields["audit_lines"]["new"][0]["line_total"], "360.00")

        # تعديل بلا تغيير فعلي: لا حدث.
        count = len(self._events("sales_quotation", qid))
        self.client.patch(
            f"/api/retail/quotations/{qid}/", self._quotation_body(price="120", notes="خصم خاص"), format="json"
        )
        self.assertEqual(len(self._events("sales_quotation", qid)), count)

        self.assertEqual(self.client.post(f"/api/retail/quotations/{qid}/send/").status_code, 200)
        send = self._events("sales_quotation", qid)[-1]
        self.assertEqual(send.action, "send")
        self.assertEqual(send.details["from_status"], "DRAFT")
        self.assertEqual(send.details["to_status"], "SENT")

        self.assertEqual(self.client.post(f"/api/retail/quotations/{qid}/accept/").status_code, 200)
        accept = self._events("sales_quotation", qid)[-1]
        self.assertEqual((accept.action, accept.details["to_status"]), ("accept", "ACCEPTED"))

        resp = self.client.post(f"/api/retail/quotations/{qid}/convert_to_order/")
        self.assertEqual(resp.status_code, 201, resp.content)
        convert = self._events("sales_quotation", qid)[-1]
        self.assertEqual(convert.action, "convert")
        self.assertEqual(convert.details["target"]["resource_type"], "sales_order")
        self.assertEqual(convert.details["target"]["object_id"], resp.data["id"])
        order_create = self._events("sales_order", resp.data["id"])[0]
        self.assertEqual(order_create.action, "create")
        self.assertEqual(order_create.details["quotation"], SalesQuotation.objects.get(pk=qid).number)

    def test_quotation_reject_and_delete_are_audited(self):
        resp = self.client.post("/api/retail/quotations/", self._quotation_body(), format="json")
        qid, number = resp.data["id"], resp.data["number"]
        self.assertEqual(self.client.post(f"/api/retail/quotations/{qid}/reject/").status_code, 200)
        reject = self._events("sales_quotation", qid)[-1]
        self.assertEqual((reject.action, reject.details["to_status"]), ("reject", "REJECTED"))
        # الحذف بعد الرفض مرفوض (حارس ٢٨/١٢: غير المسودة لا تُحذف)، فالحذف
        # المُدقَّق يُختبر على عرض مسودة جديد — والتدقيق نفسه هو المحمي.
        self.assertEqual(self.client.delete(f"/api/retail/quotations/{qid}/").status_code, 400)
        draft = self.client.post("/api/retail/quotations/", self._quotation_body(), format="json")
        draft_id, draft_number = draft.data["id"], draft.data["number"]
        resp = self.client.delete(f"/api/retail/quotations/{draft_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        delete = self._events("sales_quotation", draft_id)[-1]
        self.assertEqual(delete.action, "delete")
        self.assertEqual(delete.label, draft_number)
        self.assertEqual(delete.object_id, draft_id)
        self.assertEqual(len(delete.details["snapshot"]["audit_lines"]), 1)

    def test_order_create_update_confirm_cancel_and_invoice_conversion(self):
        order = self._confirmed_order(qty="10")
        self.assertTrue(self._events("sales_order", order.pk))
        resp = self.client.patch(
            f"/api/retail/orders/{order.pk}/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "order_date": self.today,
                "notes": "تعديل",
                "lines": [{"product": self.product.pk, "quantity": "8", "unit_price": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        update = self._events("sales_order", order.pk)[-1]
        self.assertEqual(update.action, "update")
        fields = {c["field"]: c for c in update.details["changes"]}
        self.assertEqual(fields["audit_lines"]["old"][0]["quantity"], "10.000")
        self.assertEqual(fields["audit_lines"]["new"][0]["quantity"], "8.000")
        self.assertEqual(fields["total"]["old"], "1000.00")
        self.assertEqual(fields["total"]["new"], "800.00")

        before_stock = self._stock()
        resp = self.client.post(f"/api/retail/orders/{order.pk}/convert_to_invoice/")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._stock(), before_stock)
        convert = self._events("sales_order", order.pk)[-1]
        self.assertEqual(convert.action, "convert")
        self.assertEqual(convert.details["target"]["resource_type"], "sales_invoice")
        self.assertEqual(convert.details["target"]["object_id"], resp.data["id"])
        self.assertEqual(convert.user, self.user)

    def test_order_confirm_and_cancel_are_audited(self):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "order_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": "2", "unit_price": "100", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/retail/orders/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        oid = resp.data["id"]
        self.assertEqual(self._events("sales_order", oid)[0].action, "create")
        self.assertEqual(self.client.post(f"/api/retail/orders/{oid}/confirm/").status_code, 200)
        confirm = self._events("sales_order", oid)[-1]
        self.assertEqual(
            (confirm.action, confirm.details["from_status"], confirm.details["to_status"]),
            ("confirm", "DRAFT", "CONFIRMED"),
        )
        self.assertEqual(self.client.post(f"/api/retail/orders/{oid}/cancel/").status_code, 200)
        cancel = self._events("sales_order", oid)[-1]
        self.assertEqual(
            (cancel.action, cancel.details["from_status"], cancel.details["to_status"]),
            ("cancel", "CONFIRMED", "CANCELLED"),
        )
        # فشل العملية لا يترك حدثًا.
        count = len(self._events("sales_order", oid))
        self.assertEqual(self.client.post(f"/api/retail/orders/{oid}/convert_to_invoice/").status_code, 400)
        self.assertEqual(len(self._events("sales_order", oid)), count)

    def test_sales_return_create_update_delete_are_audited(self):
        invoice = self._post_invoice(qty="5")
        inv = SalesInvoice.objects.get(pk=invoice["id"])
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "sales_invoice": inv.pk,
            "return_date": self.today,
            "lines": [
                {
                    "product": self.product.pk,
                    "invoice_line": inv.lines.first().pk,
                    "quantity": "2",
                    "unit_price": "100",
                    "tax_rate": "0",
                }
            ],
        }
        resp = self.client.post("/api/retail/returns/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        rid = resp.data["id"]
        create = self._events("sales_return", rid)[0]
        self.assertEqual(create.action, "create")
        self.assertEqual(create.details["snapshot"]["sales_invoice"], inv.pk)

        # لا مسار تعديل للبنود في واجهة المرتجع؛ التعديل المتاح رأس المستند فقط.
        resp = self.client.patch(f"/api/retail/returns/{rid}/", {"notes": "سبب المرتجع"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        update = self._events("sales_return", rid)[-1]
        self.assertEqual(update.action, "update")
        fields = {c["field"]: c for c in update.details["changes"]}
        self.assertEqual((fields["notes"]["old"], fields["notes"]["new"]), ("", "سبب المرتجع"))
        self.assertNotIn("audit_lines", fields)
        self.assertEqual(update.user, self.user)

        stock = self._stock()
        resp = self.client.delete(f"/api/retail/returns/{rid}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertEqual(self._events("sales_return", rid)[-1].action, "delete")
        self.assertEqual(self._stock(), stock)
        self.assertFalse(SalesReturn.objects.filter(pk=rid).exists())

    def test_sales_invoice_draft_delete_keeps_snapshot(self):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": "2", "unit_price": "100", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        iid = resp.data["id"]
        self.assertEqual(self.client.delete(f"/api/retail/invoices/{iid}/").status_code, 204)
        delete = AuditLog.objects.filter(resource_type="sales_invoice", object_id=iid, action="delete").get()
        snap = delete.details["snapshot"]
        self.assertEqual(snap["customer"], self.customer.pk)
        self.assertEqual(Decimal(snap["total"]), Decimal("200"))
        self.assertEqual(snap["lines"], 1)

    def test_audit_failure_rolls_back_the_operation(self):
        from unittest import mock

        resp = self.client.post("/api/retail/quotations/", self._quotation_body(), format="json")
        qid = resp.data["id"]
        with mock.patch("retail.views.log_model_change", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.client.post(f"/api/retail/quotations/{qid}/send/")
        self.assertEqual(SalesQuotation.objects.get(pk=qid).status, "DRAFT")
        self.assertEqual(SalesOrder.objects.count(), 0)


class SalesChainFixTests(BundleBBase):
    def test_patch_sales_return_with_lines_is_a_clear_400(self):
        invoice = self._post_invoice(qty="5")
        inv = SalesInvoice.objects.get(pk=invoice["id"])
        line = {
            "product": self.product.pk,
            "invoice_line": inv.lines.first().pk,
            "quantity": "2",
            "unit_price": "100",
            "tax_rate": "0",
        }
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "sales_invoice": inv.pk,
            "return_date": self.today,
            "lines": [line],
        }
        resp = self.client.post("/api/retail/returns/", body, format="json")
        rid = resp.data["id"]
        body["lines"] = [{**line, "quantity": "3"}]
        resp = self.client.patch(f"/api/retail/returns/{rid}/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("lines", resp.data)
        sales_return = SalesReturn.objects.get(pk=rid)
        self.assertEqual(sales_return.lines.get().quantity, Decimal("2"))
        # لا حدث تعديل للمحاولة المرفوضة.
        self.assertFalse(AuditLog.objects.filter(resource_type="sales_return", object_id=rid, action="update").exists())

    def test_accept_expired_quotation_persists_expired_status(self):
        import datetime

        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "quotation_date": self.today,
            "valid_until": str(datetime.date.today() - datetime.timedelta(days=1)),
            "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "100", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/retail/quotations/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        qid = resp.data["id"]
        resp = self.client.post(f"/api/retail/quotations/{qid}/accept/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("صلاحية", resp.data["detail"])
        self.assertEqual(SalesQuotation.objects.get(pk=qid).status, SalesQuotation.Status.EXPIRED)
        # المنتهي لا يُقبل ولا يُحوَّل بعد ذلك.
        self.assertEqual(self.client.post(f"/api/retail/quotations/{qid}/accept/").status_code, 400)
        self.assertEqual(self.client.post(f"/api/retail/quotations/{qid}/convert_to_order/").status_code, 400)
        self.assertFalse(SalesOrder.objects.exists())
