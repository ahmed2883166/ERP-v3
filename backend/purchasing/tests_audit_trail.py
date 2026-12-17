"""سجل التدقيق لدورة المشتريات: GRN، مرتجع الشراء، RFQ، عرض المورّد، ومسودات PO/PI.

الفجوات التي يغطيها هذا الملف: تعديل المسودة وحذفها، وإنشاء المرتجع،
وإرسال/إلغاء طلب العروض، وإنشاء/تعديل/إرسال/رفض/حذف عرض المورّد،
والترسية (أمر شراء ناتج + عرض فائز + عروض مرفوضة بالترسية).
كل حدث يحمل الفاعل والوقت، والتعديل يحمل القيم القديمة والجديدة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from partners.models import Supplier
from purchasing.models import (
    PurchaseOrder,
    SupplierQuote,
    SupplierQuoteLine,
    SupplierRFQ,
    SupplierRFQLine,
)
from purchasing.services import award_rfq
from purchasing.tests import make_approver, make_company
from retail.models import Product


class AuditTrailBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.today = datetime.date.today()
        cls.today_str = str(cls.today)
        cls.supplier = Supplier.objects.create(company=cls.company, name="مورد التدقيق")
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف تدقيق",
            sku="AUD-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()

    # -- أدوات ---------------------------------------------------------
    def events(self, resource_type, object_id, action=None):
        qs = AuditLog.objects.filter(company=self.company, resource_type=resource_type, object_id=object_id)
        if action is not None:
            qs = qs.filter(action=action)
        return list(qs.order_by("id"))

    def actions(self, resource_type, object_id):
        return [event.action for event in self.events(resource_type, object_id)]

    def _post(self, url, body):
        resp = self.client.post(url, body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _patch(self, url, body):
        resp = self.client.patch(url, body, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def order_body(self, qty="10"):
        return {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "order_date": self.today_str,
            "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": "50", "tax_rate": "0"}],
        }

    def create_order(self, qty="10"):
        return self._post("/api/purchasing/orders/", self.order_body(qty))

    def approve_order(self, order_id):
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/purchasing/orders/{order_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def create_invoice(self, qty="10"):
        return self._post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": self.today_str,
                "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": "50", "tax_rate": "0"}],
            },
        )

    def create_return(self):
        return self._post(
            "/api/purchasing/returns/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "return_date": self.today_str,
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_cost": "50", "tax_rate": "0"}],
            },
        )

    def create_grn(self, order_id):
        order = PurchaseOrder.objects.get(pk=order_id)
        return self._post(
            "/api/purchasing/goods-receipts/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "purchase_order": order_id,
                "receipt_date": self.today_str,
                "received_by_name": "أمين المخزن",
                "lines": [{"purchase_order_line": order.lines.get().pk, "received_quantity": "4"}],
            },
        )

    def create_rfq(self):
        return self._post(
            "/api/purchasing/rfqs/",
            {
                "branch": self.branch.pk,
                "rfq_date": self.today_str,
                "notes": "طلب تدقيق",
                "lines": [{"product": self.product.pk, "quantity": "10"}],
            },
        )

    def create_quote(self, rfq_id):
        rfq = SupplierRFQ.objects.get(pk=rfq_id)
        return self._post(
            "/api/purchasing/quotes/",
            {
                "rfq": rfq_id,
                "supplier": self.supplier.pk,
                "delivery_days": 3,
                "lines": [{"rfq_line": rfq.lines.get().pk, "unit_price": "40"}],
            },
        )


class PurchaseOrderAuditTests(AuditTrailBase):
    def test_draft_update_logs_old_and_new_with_actor(self):
        order = self.create_order()
        self._patch(f"/api/purchasing/orders/{order['id']}/", {"notes": "تعديل مسودة"})
        events = self.events("purchase_order", order["id"], "update")
        self.assertEqual(len(events), 1, events)
        event = events[0]
        self.assertEqual(event.user_id, self.user.pk)
        self.assertIsNotNone(event.created_at)
        self.assertEqual(event.label, order["number"])
        changes = {change["field"]: change for change in event.details["changes"]}
        self.assertIn("notes", changes)
        self.assertEqual(changes["notes"]["old"], "")
        self.assertEqual(changes["notes"]["new"], "تعديل مسودة")

    def test_update_without_real_change_writes_no_event(self):
        order = self.create_order()
        self._patch(f"/api/purchasing/orders/{order['id']}/", {"notes": ""})
        self.assertEqual(self.events("purchase_order", order["id"], "update"), [])

    def test_line_change_surfaces_as_total_change(self):
        order = self.create_order(qty="10")
        body = self.order_body(qty="7")
        self._patch(f"/api/purchasing/orders/{order['id']}/", body)
        event = self.events("purchase_order", order["id"], "update")[0]
        changes = {change["field"]: change for change in event.details["changes"]}
        self.assertEqual(changes["total"]["old"], "500.00")
        self.assertEqual(changes["total"]["new"], "350.00")

    def test_draft_delete_logs_full_snapshot(self):
        order = self.create_order()
        resp = self.client.delete(f"/api/purchasing/orders/{order['id']}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        events = self.events("purchase_order", order["id"], "delete")
        self.assertEqual(len(events), 1, events)
        event = events[0]
        self.assertEqual(event.user_id, self.user.pk)
        self.assertEqual(event.label, order["number"])
        self.assertEqual(event.details["snapshot"]["number"], order["number"])
        self.assertEqual(event.details["snapshot"]["total"], "500.00")
        self.assertEqual(event.details["snapshot"]["supplier"], self.supplier.pk)

    def test_approved_order_delete_refused_and_not_logged(self):
        order = self.create_order()
        self.approve_order(order["id"])
        resp = self.client.delete(f"/api/purchasing/orders/{order['id']}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self.events("purchase_order", order["id"], "delete"), [])
        # الاعتماد نفسه مسجَّل بالفاعل الثاني.
        approve = self.events("purchase_order", order["id"], "approve")
        self.assertEqual(len(approve), 1)
        self.assertEqual(approve[0].user_id, self.approver.pk)


class PurchaseInvoiceAuditTests(AuditTrailBase):
    def test_draft_update_and_delete_are_logged(self):
        invoice = self.create_invoice()
        self._patch(f"/api/purchasing/invoices/{invoice['id']}/", {"notes": "مسودة معدلة"})
        update = self.events("purchase_invoice", invoice["id"], "update")
        self.assertEqual(len(update), 1)
        changes = {change["field"]: change for change in update[0].details["changes"]}
        self.assertEqual(changes["notes"]["new"], "مسودة معدلة")

        resp = self.client.delete(f"/api/purchasing/invoices/{invoice['id']}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        delete = self.events("purchase_invoice", invoice["id"], "delete")
        self.assertEqual(len(delete), 1)
        self.assertEqual(delete[0].details["snapshot"]["number"], invoice["number"])

    def test_posted_invoice_delete_refused_and_not_logged(self):
        invoice = self.create_invoice()
        resp = self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.delete(f"/api/purchasing/invoices/{invoice['id']}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self.events("purchase_invoice", invoice["id"], "delete"), [])


class PurchaseReturnAuditTests(AuditTrailBase):
    def test_create_update_delete_are_logged(self):
        purchase_return = self.create_return()
        created = self.events("purchase_return", purchase_return["id"], "create")
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].user_id, self.user.pk)
        self.assertEqual(created[0].details["snapshot"]["total"], "100.00")

        self._patch(f"/api/purchasing/returns/{purchase_return['id']}/", {"notes": "سبب الإرجاع"})
        update = self.events("purchase_return", purchase_return["id"], "update")
        self.assertEqual(len(update), 1)
        changes = {change["field"]: change for change in update[0].details["changes"]}
        self.assertEqual(changes["notes"]["new"], "سبب الإرجاع")

        resp = self.client.delete(f"/api/purchasing/returns/{purchase_return['id']}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertEqual(self.actions("purchase_return", purchase_return["id"]), ["create", "update", "delete"])


class GoodsReceiptAuditTests(AuditTrailBase):
    def test_grn_create_update_delete_are_logged(self):
        order = self.create_order()
        self.approve_order(order["id"])
        grn = self.create_grn(order["id"])
        self.assertEqual(len(self.events("goods_receipt", grn["id"], "create")), 1)

        self._patch(f"/api/purchasing/goods-receipts/{grn['id']}/", {"notes": "ملاحظة الاستلام"})
        update = self.events("goods_receipt", grn["id"], "update")
        self.assertEqual(len(update), 1)
        changes = {change["field"]: change for change in update[0].details["changes"]}
        self.assertEqual(changes["notes"]["new"], "ملاحظة الاستلام")

        resp = self.client.delete(f"/api/purchasing/goods-receipts/{grn['id']}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        delete = self.events("goods_receipt", grn["id"], "delete")
        self.assertEqual(len(delete), 1)
        self.assertEqual(delete[0].details["snapshot"]["number"], grn["number"])
        self.assertEqual(delete[0].details["snapshot"]["purchase_order"], order["id"])
        self.assertEqual(self.actions("goods_receipt", grn["id"]), ["create", "update", "delete"])


class RfqAuditTests(AuditTrailBase):
    def test_update_send_and_cancel_are_logged(self):
        rfq = self.create_rfq()
        self._patch(f"/api/purchasing/rfqs/{rfq['id']}/", {"notes": "طلب معدل"})

        resp = self.client.post(f"/api/purchasing/rfqs/{rfq['id']}/send/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/purchasing/rfqs/{rfq['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        self.assertEqual(self.actions("supplier_rfq", rfq["id"]), ["create", "update", "submit", "cancel"])
        submit = self.events("supplier_rfq", rfq["id"], "submit")[0]
        self.assertEqual(submit.details["from_status"], SupplierRFQ.Status.DRAFT)
        self.assertEqual(submit.details["to_status"], SupplierRFQ.Status.SENT)
        self.assertEqual(submit.user_id, self.user.pk)
        cancel = self.events("supplier_rfq", rfq["id"], "cancel")[0]
        self.assertEqual(cancel.details["from_status"], SupplierRFQ.Status.SENT)
        self.assertEqual(cancel.details["to_status"], SupplierRFQ.Status.CANCELLED)

    def test_send_refused_on_sent_rfq_writes_no_event(self):
        rfq = self.create_rfq()
        self.client.post(f"/api/purchasing/rfqs/{rfq['id']}/send/", {}, format="json")
        resp = self.client.post(f"/api/purchasing/rfqs/{rfq['id']}/send/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(len(self.events("supplier_rfq", rfq["id"], "submit")), 1)


class SupplierQuoteAuditTests(AuditTrailBase):
    def test_create_send_decline_are_logged(self):
        rfq = self.create_rfq()
        quote = self.create_quote(rfq["id"])
        created = self.events("supplier_quote", quote["id"], "create")
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].user_id, self.user.pk)
        self.assertEqual(created[0].details["snapshot"]["supplier"], self.supplier.pk)

        resp = self.client.post(f"/api/purchasing/quotes/{quote['id']}/send/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/purchasing/quotes/{quote['id']}/decline/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        self.assertEqual(self.actions("supplier_quote", quote["id"]), ["create", "submit", "reject"])
        reject = self.events("supplier_quote", quote["id"], "reject")[0]
        self.assertEqual(reject.details["from_status"], SupplierQuote.Status.SENT)
        self.assertEqual(reject.details["to_status"], SupplierQuote.Status.DECLINED)
        # الوسم البشري: رقم الطلب — اسم المورّد (العرض بلا رقم).
        self.assertIn(rfq["number"], reject.label)
        self.assertIn(self.supplier.name, reject.label)

    def test_quote_update_logs_price_change(self):
        rfq = self.create_rfq()
        quote = self.create_quote(rfq["id"])
        rfq_line = SupplierRFQ.objects.get(pk=rfq["id"]).lines.get().pk
        self._patch(
            f"/api/purchasing/quotes/{quote['id']}/",
            {"delivery_days": 6, "lines": [{"rfq_line": rfq_line, "unit_price": "60"}]},
        )
        update = self.events("supplier_quote", quote["id"], "update")
        self.assertEqual(len(update), 1)
        changes = {change["field"]: change for change in update[0].details["changes"]}
        self.assertEqual(changes["delivery_days"]["new"], 6)
        self.assertEqual(changes["total"]["old"], "400.00")
        self.assertEqual(changes["total"]["new"], "600.00")

    def test_draft_quote_delete_logs_snapshot(self):
        rfq = self.create_rfq()
        quote = self.create_quote(rfq["id"])
        resp = self.client.delete(f"/api/purchasing/quotes/{quote['id']}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        delete = self.events("supplier_quote", quote["id"], "delete")
        self.assertEqual(len(delete), 1)
        self.assertEqual(delete[0].details["snapshot"]["rfq"], rfq["id"])
        self.assertEqual(delete[0].details["snapshot"]["total"], "400.00")


class AwardRfqAuditTests(AuditTrailBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.other_supplier = Supplier.objects.create(company=cls.company, name="مورد ثانٍ")
        cls.third_supplier = Supplier.objects.create(company=cls.company, name="مورد ثالث")
        cls.rfq = SupplierRFQ.objects.create(
            company=cls.company,
            branch=cls.branch,
            number="RFQ-AUD-1",
            title="طلب ترسية",
            rfq_date=cls.today,
            status=SupplierRFQ.Status.QUOTED,
        )
        cls.rfq_line = SupplierRFQLine.objects.create(rfq=cls.rfq, product=cls.product, quantity=Decimal("10"))
        cls.winner = cls._quote(cls, cls.supplier, "40", SupplierQuote.Status.SENT)
        cls.loser = cls._quote(cls, cls.other_supplier, "45", SupplierQuote.Status.SENT)
        cls.draft = cls._quote(cls, cls.third_supplier, "30", SupplierQuote.Status.DRAFT)

    def setUp(self):
        super().setUp()
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.rfq.refresh_from_db()
        self.rfq_line.refresh_from_db()

    def _quote(self, supplier, price, status):
        quote = SupplierQuote.objects.create(rfq=self.rfq, supplier=supplier, status=status, delivery_days=4)
        SupplierQuoteLine.objects.create(quote=quote, rfq_line=self.rfq_line, unit_price=Decimal(price))
        return quote

    def test_award_logs_po_create_winner_approval_and_declined_quotes(self):
        order = award_rfq(self.rfq, quote_id=self.winner.pk, user=self.user)

        po_events = self.events("purchase_order", order.pk, "create")
        self.assertEqual(len(po_events), 1)
        self.assertEqual(po_events[0].user_id, self.user.pk)
        # أمر الترسية يُنشأ مسودة بلا رقم، والوسم «مسودة #المعرّف».
        self.assertEqual(po_events[0].label, order.number or f"مسودة #{order.pk}")
        self.assertEqual(po_events[0].details["rfq"], self.rfq.number)
        self.assertEqual(po_events[0].details["snapshot"]["total"], "400.00")

        winner_events = self.events("supplier_quote", self.winner.pk, "approve")
        self.assertEqual(len(winner_events), 1)
        self.assertEqual(winner_events[0].details["order"], order.number)

        loser_events = self.events("supplier_quote", self.loser.pk, "reject")
        self.assertEqual(len(loser_events), 1)
        self.assertEqual(loser_events[0].details["reason"], "awarded_other_quote")
        self.assertEqual(loser_events[0].details["awarded_quote"], self.winner.pk)

        # العرض المسودة لم تتغير حالته بالترسية، فلا حدث له.
        self.assertEqual(self.events("supplier_quote", self.draft.pk), [])

        # ترسية الطلب نفسه ما زالت مسجَّلة.
        self.assertEqual(len(self.events("supplier_rfq", self.rfq.pk, "approve")), 1)
