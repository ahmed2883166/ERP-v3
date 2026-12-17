"""مراجعة 16 ديسمبر — القسم 6، البند 17 (89): استلام الخدمة.

قبل الإصلاح: استلام خدمة يُعتمد على أمر شراء مسودة/ملغي، واستلام معتمد
لا يُلغى أبدًا (خطأ في الكمية يحجز كمية الأمر بلا مسار إصلاح)، وبوابة
الفوترة كانت تُفعّلها ورقة مسودة.
"""

from procurement.models import PurchaseServiceAcceptance
from procurement.services import accept_service_acceptance
from procurement.tests import ServiceAcceptanceTests
from purchasing.models import PurchaseOrder


class ServiceAcceptanceGuardTests(ServiceAcceptanceTests):
    def test_accepting_on_a_draft_order_is_refused(self):
        order = self._service_order()
        acc = self._create_acceptance(order)
        order.status = PurchaseOrder.Status.DRAFT
        order.save(update_fields=["status"])
        with self.assertRaises(ValueError):
            accept_service_acceptance(PurchaseServiceAcceptance.objects.get(pk=acc["id"]), user=self.approver)

    def test_cancelling_an_accepted_acceptance_restores_the_quantity(self):
        order = self._service_order()
        acc = self._create_acceptance(order)
        self._as_approver(f"/api/procurement/service-acceptances/{acc['id']}/accept/")
        # بلا سبب: مرفوض.
        resp = self.client.post(f"/api/procurement/service-acceptances/{acc['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        # بسبب: يُعكس، والكمية المتاحة تعود كاملة.
        resp = self.client.post(
            f"/api/procurement/service-acceptances/{acc['id']}/cancel/",
            {"reason": "كمية خاطئة في الاستلام"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "CANCELLED")
        from procurement.services import accepted_quantities_for_order

        self.assertEqual(accepted_quantities_for_order(order), {})
