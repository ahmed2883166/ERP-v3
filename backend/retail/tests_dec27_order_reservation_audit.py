"""حجز أمر البيع: حدث تدقيق للحجز والتحرير (٢٨ ديسمبر ٢٠٢٦).

على دفعة ٢–١٠ (head 73e39cfe) كانت `reserve_sales_order` و
`release_sales_order_reservations` تُنشئ/تحرّر صفوف حجز بلا حدث تدقيق،
فأسقطهما حارس التغطية `audit.tests_coverage`. الاختباران هنا يثبتان
الحدث نفسه (الرمز والكمية والاتجاه) لا مجرد وجود نداء `log_action`:
حدث على أمر البيع يُقرأ في سجل المستند نفسه.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError

from audit.models import AuditLog
from retail.models import SalesInvoice, SalesOrder, SalesOrderReservation, Stock
from retail.services import (
    approve_sales_invoice,
    convert_order_to_invoice,
    post_sales_invoice,
    reserved_quantity,
    submit_sales_invoice,
)

from .tests_bundle_b import BundleBBase


class OrderReservationAuditTests(BundleBBase):
    def _order_body(self, qty="3"):
        return {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "order_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": qty, "unit_price": "100", "tax_rate": "0"}],
        }

    def _confirm(self, qty="3"):
        resp = self.client.post("/api/retail/orders/", self._order_body(qty), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        order_id = resp.data["id"]
        resp = self.client.post(f"/api/retail/orders/{order_id}/confirm/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return SalesOrder.objects.get(pk=order_id)

    def _event(self, code, order_id):
        return AuditLog.objects.get(
            company=self.company,
            resource_type="sales_order",
            object_id=order_id,
            details__code=code,
        )

    def test_confirm_writes_the_reservation_and_its_audit_event(self):
        order = self._confirm("3")
        reservation = SalesOrderReservation.objects.get(order=order, released=False)
        self.assertEqual(reservation.quantity, Decimal("3"))
        event = self._event("ORDER_RESERVATION_CREATED", order.pk)
        self.assertEqual(event.action, "update")
        self.assertEqual(event.user, self.user)
        self.assertEqual(event.details["reservations"][0]["order_line"], reservation.order_line_id)
        self.assertEqual(event.details["reservations"][0]["product"], self.product.pk)
        self.assertEqual(event.details["reservations"][0]["quantity"], "3.000")

    def test_cancel_releases_the_reservation_and_audits_the_release(self):
        order = self._confirm("3")
        resp = self.client.post(f"/api/retail/orders/{order.pk}/cancel/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(SalesOrderReservation.objects.filter(order=order, released=False).exists())
        event = self._event("ORDER_RESERVATION_RELEASED", order.pk)
        self.assertEqual(event.action, "update")
        self.assertEqual(event.user, self.user)
        self.assertEqual(event.details["released"], 1)

    def test_full_invoicing_releases_the_reservation(self):
        """فوترة الأمر كاملًا تُحرِّر حجزه بعد الترحيل الناجح وحده."""
        order = self._confirm("3")
        self.assertEqual(reserved_quantity(company=self.company, product=self.product), Decimal("3.000"))
        invoice = convert_order_to_invoice(order, created_by=self.user)
        submit_sales_invoice(invoice, user=self.user)
        approve_sales_invoice(invoice, user=self.approver)
        # الإرسال والاعتماد لا يمسّان الحجز: التحرير داخل معاملة الترحيل الناجح.
        self.assertEqual(reserved_quantity(company=self.company, product=self.product), Decimal("3.000"))
        post_sales_invoice(invoice, created_by=self.approver)
        self.assertEqual(reserved_quantity(company=self.company, product=self.product), Decimal("0.000"))
        self.assertFalse(SalesOrderReservation.objects.filter(order=order, released=False).exists())

    def test_failed_posting_keeps_the_reservation(self):
        """ترحيل فاشل لا يحرّر الحجز — وإلا خرجت كمية من المتاح بلا بيع."""
        order = self._confirm("3")
        invoice = convert_order_to_invoice(order, created_by=self.user)
        submit_sales_invoice(invoice, user=self.user)
        approve_sales_invoice(invoice, user=self.approver)
        # رصيد صفر: الترحيل يفشل بعد أن يكون قد قيّد جزءًا من العملية.
        Stock.objects.filter(branch=self.branch, product=self.product).update(quantity=Decimal("0"))
        with self.assertRaises((ValueError, ValidationError)):
            post_sales_invoice(invoice, created_by=self.approver)
        invoice.refresh_from_db()
        self.assertNotEqual(invoice.status, SalesInvoice.Status.POSTED)
        self.assertEqual(reserved_quantity(company=self.company, product=self.product), Decimal("3.000"))
        self.assertTrue(SalesOrderReservation.objects.filter(order=order, released=False).exists())
