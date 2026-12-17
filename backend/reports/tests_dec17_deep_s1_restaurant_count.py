"""البند ٧ من قسم ١: عدّاد طلبات المطعم في تقرير الضريبة غير مقيد بالفترة.

`_restaurant_tax_totals` كان يعدّ كل قيود المطعم على 2100 منذ البداية
(`len(entry_ids)`) بينما الضريبة نفسها مقيدة بالفترة، فيعرض تقرير شهر
عدد طلبات كل الشهور.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from reports.services import sales_tax
from tax.tests_dec17_restaurant_vat import month_bounds
from restaurant.models import MenuItem
from restaurant.tests import make_company

ORDERS_URL = "/api/restaurant/orders/"


class RestaurantOrderCountPeriodScopeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cola = MenuItem.objects.create(company=self.company, name="كولا", price=Decimal("100"))
        today = datetime.date.today()
        self.month_start, self.month_end = month_bounds(today)
        self.next_start, self.next_end = month_bounds(self.month_end + datetime.timedelta(days=1))

    def _paid_order(self):
        resp = self.client.post(
            ORDERS_URL,
            {
                "table_number": "V7",
                "lines": [
                    {
                        "menu_item": self.cola.pk,
                        "description": "كولا",
                        "quantity": "2",
                        "unit_price": "100",
                        "tax_rate": "14",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        paid = self.client.patch(f"{ORDERS_URL}{resp.data['id']}/", {"status": "PAID"}, format="json")
        self.assertEqual(paid.status_code, 200, paid.content)

    def test_order_count_is_limited_to_the_period(self):
        self._paid_order()
        this_month = sales_tax(self.company, self.month_start, self.month_end)
        self.assertEqual(this_month["output"]["restaurant_orders"], 1)
        next_month = sales_tax(self.company, self.next_start, self.next_end)
        self.assertEqual(next_month["output"]["restaurant_orders"], 0)
