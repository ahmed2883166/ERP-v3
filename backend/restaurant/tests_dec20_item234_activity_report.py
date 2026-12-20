"""بند ٢٣٤ — المطعم بلا تقرير نشاط.

كان فيه طلبات وضريبة ومرتجعات، لكن مفيش تقرير نشاط: لا عدد طلبات ولا
إجمالي يومي ولا نصيب أصناف. تقرير الضريبة الشهري مش بديل — بيقرا الضريبة
وحدها وبأساس تاريخ مختلف، فمجموعه كان يخالف إجمالي الدفتر.

التقرير الجديد يقرأ التاريخ من الحركة في الدفتر (قبض الخزينة للطلب، تاريخ
المرتجع) ويعرض رقم المستند ورقم الأستاذ وفرقهما.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from restaurant.models import MenuItem
from restaurant.reports import restaurant_activity_report
from restaurant.tests import make_company
from treasury.models import TreasuryAccount

ORDERS_URL = "/api/restaurant/orders/"
ACTIVITY_URL = "/api/restaurant/orders/activity/"


class RestaurantActivityReportTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.treasury = TreasuryAccount.objects.get(company=self.company, branch=self.branch)
        self.cola = MenuItem.objects.create(company=self.company, name="كولا", price=Decimal("100"), category="مشروبات")
        self.bread = MenuItem.objects.create(company=self.company, name="عيش", price=Decimal("50"), category="مخبوزات")

    def _paid_order(self, quantity="2", tax_rate="14"):
        resp = self.client.post(
            ORDERS_URL,
            {
                "table_number": "T1",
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
        order_id = resp.data["id"]
        self.last_line_id = resp.data["lines"][0]["id"]
        paid = self.client.patch(f"{ORDERS_URL}{order_id}/", {"status": "PAID"}, format="json")
        self.assertEqual(paid.status_code, 200, paid.content)
        return order_id

    def test_report_has_daily_rows_and_totals(self):
        self._paid_order()
        report = restaurant_activity_report(self.company)
        self.assertEqual(len(report["days"]), 1)
        day = report["days"][0]
        self.assertEqual(day["orders"], 1)
        self.assertEqual(Decimal(day["subtotal"]), Decimal("200"))
        self.assertEqual(Decimal(day["tax"]), Decimal("28"))
        self.assertEqual(Decimal(day["net_total"]), Decimal("228"))
        self.assertEqual(Decimal(report["totals"]["net_total"]), Decimal("228"))
        self.assertEqual(report["totals"]["orders"], 1)

    def test_report_matches_the_ledger(self):
        self._paid_order()
        report = restaurant_activity_report(self.company)
        self.assertEqual(Decimal(report["ledger"]["revenue"]), Decimal("200"))
        self.assertEqual(Decimal(report["ledger"]["vat"]), Decimal("28"))
        self.assertEqual(report["ledger"]["revenue_difference"], "0.00")
        self.assertEqual(report["ledger"]["vat_difference"], "0.00")
        self.assertTrue(report["matches_ledger"])

    def test_return_reduces_the_day_net(self):
        order_id = self._paid_order(quantity="4")
        resp = self.client.post(
            f"{ORDERS_URL}{order_id}/returns/",
            {"reason": "طبق مرتجع", "lines": [{"line": self.last_line_id, "quantity": "2"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        report = restaurant_activity_report(self.company)
        day = report["days"][0]
        self.assertEqual(day["orders"], 1)
        self.assertEqual(day["returns"], 1)
        self.assertEqual(Decimal(day["net_subtotal"]), Decimal("200"))
        self.assertEqual(Decimal(day["net_tax"]), Decimal("28"))
        self.assertTrue(report["matches_ledger"])

    def test_category_breakdown_nets_the_return(self):
        order_id = self._paid_order(quantity="4")
        self.client.post(
            f"{ORDERS_URL}{order_id}/returns/",
            {"reason": "طبق مرتجع", "lines": [{"line": self.last_line_id, "quantity": "2"}]},
            format="json",
        )
        report = restaurant_activity_report(self.company)
        drinks = next(row for row in report["by_category"] if row["category"] == "مشروبات")
        self.assertEqual(Decimal(drinks["quantity"]), Decimal("2"))
        self.assertEqual(Decimal(drinks["subtotal"]), Decimal("200"))

    def test_period_filter_excludes_other_days(self):
        self._paid_order()
        report = restaurant_activity_report(
            self.company, date_from=datetime.date(2020, 1, 1), date_to=datetime.date(2020, 1, 31)
        )
        self.assertEqual(report["days"], [])
        self.assertEqual(report["totals"]["orders"], 0)

    def test_endpoint_returns_the_report(self):
        self._paid_order()
        resp = self.client.get(ACTIVITY_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["totals"]["orders"], 1)
        self.assertTrue(resp.data["matches_ledger"])

    def test_endpoint_rejects_a_bad_date(self):
        resp = self.client.get(ACTIVITY_URL, {"date_from": "not-a-date"})
        self.assertEqual(resp.status_code, 400, resp.content)
