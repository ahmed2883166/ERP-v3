"""RES-3 · RES-4 — الطلب لا يُنشأ ولا يُعدَّل في حالة نهائية.

RES-3: إنشاء طلب بحالة RETURNED كان يمرّ 201 بلا فاتورة ولا قيد ولا مسار
استرداد — مرتجع على بيع لم يقع.
RES-4: الطلب الملغي كان قابلًا لتعديل بنوده وحذفه، وقيود الإلغاء (وعكس القبض
إن وُجد) باقية في الدفتر — مستند يخالف أثره.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from restaurant.models import MenuItem, RestaurantOrder
from restaurant.tests import make_company

ORDERS_URL = "/api/restaurant/orders/"


class FinalStatusOrderTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cola = MenuItem.objects.create(company=self.company, name="كولا", price=Decimal("100"), category="مشروبات")

    def _payload(self, status=None):
        body = {
            "table_number": "T1",
            "lines": [
                {
                    "menu_item": self.cola.pk,
                    "description": "كولا",
                    "quantity": "1",
                    "unit_price": "100",
                    "tax_rate": "14",
                }
            ],
        }
        if status is not None:
            body["status"] = status
        return body

    # ————— RES-3 —————

    def test_a_returned_order_cannot_be_created_directly(self):
        for status in ("RETURNED", "PARTIALLY_RETURNED"):
            resp = self.client.post(ORDERS_URL, self._payload(status), format="json")
            self.assertEqual(resp.status_code, 400, f"{status}: {resp.content}")
            self.assertIn("status", resp.data)

    def test_a_pending_order_is_still_created(self):
        resp = self.client.post(ORDERS_URL, self._payload("PENDING"), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)

    # ————— RES-4 —————

    def _cancelled(self):
        resp = self.client.post(ORDERS_URL, self._payload(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        order = RestaurantOrder.objects.get(pk=resp.data["id"])
        order.status = RestaurantOrder.Status.CANCELLED
        order.save(update_fields=["status"])
        return order

    def test_a_cancelled_order_cannot_be_edited(self):
        order = self._cancelled()
        resp = self.client.patch(f"{ORDERS_URL}{order.pk}/", {"table_number": "T9"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("ملغي", str(resp.data))

    def test_a_cancelled_order_cannot_be_deleted(self):
        order = self._cancelled()
        resp = self.client.delete(f"{ORDERS_URL}{order.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(RestaurantOrder.objects.filter(pk=order.pk).exists())

    def test_a_pending_order_can_still_be_edited(self):
        resp = self.client.post(ORDERS_URL, self._payload(), format="json")
        order = RestaurantOrder.objects.get(pk=resp.data["id"])
        resp = self.client.patch(f"{ORDERS_URL}{order.pk}/", {"table_number": "T9"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
