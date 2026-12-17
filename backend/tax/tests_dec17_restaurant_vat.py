"""بند ٤٥ — ضريبة المطعم تدخل إقرار الشهر اللي اتحسبت فيه.

طلب المطعم يرحّل ضريبته إلى 2100 بقيد قبض خزينة. الإقرار كان يُبنى من
مستندات المبيعات وحدها، فطلب المطعم ما كانش يدخل مخرجات شهره: ضريبته تقف
في 2100 وتظهر كرصيد افتتاحي في إقرار الشهر التالي فقط — ضريبة شهر تُعلن في
شهر آخر. الإصلاح يقرأ ضريبة المطعم من قيود 2100 داخل الفترة نفسها، بالقيد
الوحيد (قبض/مرتجع/إلغاء) فلا تُحتسب مرتين.
"""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase
from restaurant.models import MenuItem, RestaurantOrder
from restaurant.tests import make_company
from rest_framework.test import APIClient
from tax.services import create_vat_return, vat_preview

ORDERS_URL = "/api/restaurant/orders/"


def month_bounds(day):
    return day.replace(day=1), day.replace(day=calendar.monthrange(day.year, day.month)[1])


class RestaurantVatInReturnTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cola = MenuItem.objects.create(company=self.company, name="كولا", price=Decimal("100"))
        self.today = datetime.date.today()
        self.month_start, self.month_end = month_bounds(self.today)
        self.next_start, self.next_end = month_bounds(self.month_end + datetime.timedelta(days=1))

    def _paid_order(self, quantity="2", tax_rate="14"):
        resp = self.client.post(
            ORDERS_URL,
            {
                "table_number": "V1",
                "lines": [
                    {
                        "menu_item": self.cola.pk,
                        "description": "كولا",
                        "quantity": quantity,
                        "unit_price": "100",
                        "tax_rate": tax_rate,
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        paid = self.client.patch(f"{ORDERS_URL}{resp.data['id']}/", {"status": "PAID"}, format="json")
        self.assertEqual(paid.status_code, 200, paid.content)
        return resp.data["id"]

    def test_restaurant_tax_is_in_its_own_month_return(self):
        self._paid_order()
        preview = vat_preview(self.company, self.month_start, self.month_end)
        self.assertEqual(Decimal(preview["output_tax"]), Decimal("28.00"))
        self.assertEqual(Decimal(preview["opening_balance"]), Decimal("0.00"))
        self.assertEqual(Decimal(preview["net_payable"]), Decimal("28.00"))

    def test_next_month_does_not_announce_it_twice(self):
        self._paid_order()
        this_month = vat_preview(self.company, self.month_start, self.month_end)
        self.assertEqual(Decimal(this_month["net_payable"]), Decimal("28.00"))
        next_month = vat_preview(self.company, self.next_start, self.next_end)
        self.assertEqual(Decimal(next_month["opening_balance"]), Decimal("28.00"))
        self.assertEqual(Decimal(next_month["output_tax"]), Decimal("0.00"))
        self.assertEqual(Decimal(next_month["net_payable"]), Decimal("28.00"))

        # الإقرار نفسه يحمل الضريبة في مخرجات شهرها (لا كرصيد افتتاحي).
        vat_return = create_vat_return(self.company, self.month_start, self.month_end, user=self.user)
        self.assertEqual(Decimal(vat_return.output_tax), Decimal("28.00"))
        self.assertEqual(Decimal(vat_return.net_payable), Decimal("28.00"))

    def test_partial_return_reduces_the_same_month_tax(self):
        order_id = self._paid_order()
        order = RestaurantOrder.objects.get(pk=order_id)
        line = order.lines.first()
        returned = self.client.post(
            f"{ORDERS_URL}{order_id}/returns/",
            {"lines": [{"line": line.pk, "quantity": "1"}]},
            format="json",
        )
        self.assertEqual(returned.status_code, 200, returned.content)
        preview = vat_preview(self.company, self.month_start, self.month_end)
        self.assertEqual(Decimal(preview["output_tax"]), Decimal("14.00"))
        self.assertEqual(Decimal(preview["net_payable"]), Decimal("14.00"))

    def test_cancelled_order_leaves_no_tax_in_the_return(self):
        order_id = self._paid_order()
        cancelled = self.client.post(f"{ORDERS_URL}{order_id}/cancel/", {"reason": "العميل ألغى"}, format="json")
        self.assertEqual(cancelled.status_code, 200, cancelled.content)
        preview = vat_preview(self.company, self.month_start, self.month_end)
        self.assertEqual(Decimal(preview["output_tax"]), Decimal("0.00"))
        self.assertEqual(Decimal(preview["net_payable"]), Decimal("0.00"))
