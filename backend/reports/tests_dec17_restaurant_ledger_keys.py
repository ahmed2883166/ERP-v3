"""مفاتيح تقرير ضريبة المطعم كلها من الدفتر لا من المستندات (قرار ١٧ ديسمبر).

الطلب يرحّل الإيراد على 4000 والضريبة على 2100 في قيد خزينة واحد، فالدفتر
يحمل الرقمين. المفاتيح الإضافية (عدد الطلبات/المرتجعات والإجمالي قبل
الضريبة) تُقرأ من نفس القيود، فلا يظهر في التقرير رقم مصدره المستند.
"""

from decimal import Decimal

from reports.services import sales_tax
from restaurant.models import RestaurantOrder
from tax.tests_dec17_restaurant_vat import ORDERS_URL, RestaurantVatInReturnTests


class RestaurantLedgerKeysTests(RestaurantVatInReturnTests):
    def _payload(self):
        return sales_tax(self.company, self.month_start, self.month_end)

    def test_keys_come_from_the_same_ledger_entries(self):
        self._paid_order()
        payload = self._payload()["output"]
        self.assertEqual(Decimal(payload["restaurant_subtotal"]), Decimal("200.00"))
        self.assertEqual(Decimal(payload["restaurant_tax"]), Decimal("28.00"))
        self.assertEqual(payload["restaurant_orders_distinct"], 1)
        self.assertEqual(payload["restaurant_returns"], 0)
        self.assertEqual(Decimal(payload["restaurant_returns_tax"]), Decimal("0.00"))

    def test_partial_return_shrinks_subtotal_and_tax(self):
        order_id = self._paid_order()
        line = RestaurantOrder.objects.get(pk=order_id).lines.first()
        returned = self.client.post(
            f"{ORDERS_URL}{order_id}/returns/",
            {"lines": [{"line": line.pk, "quantity": "1"}]},
            format="json",
        )
        self.assertEqual(returned.status_code, 200, returned.content)
        payload = self._payload()["output"]
        self.assertEqual(Decimal(payload["restaurant_subtotal"]), Decimal("100.00"))
        self.assertEqual(Decimal(payload["restaurant_tax"]), Decimal("14.00"))
        self.assertEqual(payload["restaurant_returns"], 1)
        self.assertEqual(Decimal(payload["restaurant_returns_tax"]), Decimal("-14.00"))

    def test_cancelled_order_leaves_zero_tax_and_zero_subtotal(self):
        order_id = self._paid_order()
        cancelled = self.client.post(f"{ORDERS_URL}{order_id}/cancel/", {"reason": "العميل ألغى"}, format="json")
        self.assertEqual(cancelled.status_code, 200, cancelled.content)
        payload = self._payload()["output"]
        self.assertEqual(Decimal(payload["restaurant_tax"]), Decimal("0.00"))
        self.assertEqual(Decimal(payload["restaurant_subtotal"]), Decimal("0.00"))
