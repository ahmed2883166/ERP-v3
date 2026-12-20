"""تقرير نشاط المطعم يخصم الطلب المدفوع الملغى (بند ٢١٥).

العيب: التقرير كان يجمع إجماليات وأعداد الأوردرات المدفوعة **بتاريخ القبض**
ولا يخصم الملغى منها خالص، بينما `cancel_paid_order` تعكس 4000/2100 في
الدفتر. فأوردر مدفوع اتلغى كان يظهر إيرادًا كاملًا في التقرير وإيراده صفرًا
في الأستاذ — رقم يخالف الدفتر في كل إلغاء.

الإصلاح: الطلب المدفوع يبقى في يوم قبضه، والإلغاء يُخصم في **يوم الإلغاء**
(تاريخ حركة العكس في الدفتر) من الإجمالي والعدد، وبنود الطلب الملغى تُخصم
من نصيب التصنيفات، وقيد الإلغاء يدخل المقارنة بترحيله هو لا بتاريخ القبض.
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


class CancelledOrderReportTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.treasury = TreasuryAccount.objects.get(company=self.company, branch=self.branch)
        self.cola = MenuItem.objects.create(company=self.company, name="كولا", price=Decimal("100"), category="مشروبات")

    def _paid_order(self, quantity="2"):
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
                        "tax_rate": "14",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order_id = resp.data["id"]
        paid = self.client.patch(f"{ORDERS_URL}{order_id}/", {"status": "PAID"}, format="json")
        self.assertEqual(paid.status_code, 200, paid.content)
        return order_id

    def _cancel(self, order_id):
        resp = self.client.post(f"{ORDERS_URL}{order_id}/cancel/", {"reason": "العميل غيّر رأيه"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp

    def _shift_receipt(self, order_id, days):
        from restaurant.models import RestaurantOrder

        order = RestaurantOrder.objects.get(pk=order_id)
        txn = order.treasury_transaction
        txn.transaction_date = txn.transaction_date - datetime.timedelta(days=days)
        txn.save(update_fields=["transaction_date"])

    def test_cancelled_order_is_deducted_from_the_day(self):
        order_id = self._paid_order()
        self._cancel(order_id)

        report = restaurant_activity_report(self.company)
        self.assertEqual(len(report["days"]), 1)
        day = report["days"][0]
        self.assertEqual(day["orders"], 1)
        self.assertEqual(day["cancelled"], 1)
        self.assertEqual(day["net_orders"], 0)
        self.assertEqual(Decimal(day["subtotal"]), Decimal("200"))
        self.assertEqual(Decimal(day["cancelled_subtotal"]), Decimal("200"))
        self.assertEqual(Decimal(day["net_subtotal"]), Decimal("0"))
        self.assertEqual(Decimal(day["net_total"]), Decimal("0"))
        self.assertEqual(report["totals"]["cancelled"], 1)
        self.assertEqual(report["totals"]["net_orders"], 0)
        self.assertEqual(Decimal(report["totals"]["net_total"]), Decimal("0"))

    def test_report_matches_the_ledger_after_a_cancellation(self):
        """كان بيخالف الأستاذ: ٢٢٨ في التقرير مقابل صفر في الدفتر."""
        order_id = self._paid_order()
        self._cancel(order_id)

        report = restaurant_activity_report(self.company)
        self.assertEqual(Decimal(report["ledger"]["revenue"]), Decimal("0"))
        self.assertEqual(Decimal(report["ledger"]["vat"]), Decimal("0"))
        self.assertEqual(report["ledger"]["revenue_difference"], "0.00")
        self.assertEqual(report["ledger"]["vat_difference"], "0.00")
        self.assertTrue(report["matches_ledger"])

    def test_cancellation_on_a_later_day_lands_on_its_own_day(self):
        order_id = self._paid_order()
        self._shift_receipt(order_id, 10)
        self._cancel(order_id)

        report = restaurant_activity_report(self.company)
        self.assertEqual(len(report["days"]), 2)
        sale_day, cancel_day = report["days"]
        self.assertEqual(Decimal(sale_day["net_total"]), Decimal("228"))
        self.assertEqual(sale_day["cancelled"], 0)
        self.assertEqual(cancel_day["orders"], 0)
        self.assertEqual(cancel_day["cancelled"], 1)
        self.assertEqual(Decimal(cancel_day["net_total"]), Decimal("-228"))
        self.assertEqual(Decimal(report["totals"]["net_total"]), Decimal("0"))
        self.assertTrue(report["matches_ledger"])

    def test_period_limited_to_the_cancellation_day(self):
        """الفترة اللي فيها الإلغاء بس: التقرير والأستاذ الاتنين صفر عن البيع."""
        order_id = self._paid_order()
        self._shift_receipt(order_id, 10)
        self._cancel(order_id)
        today = datetime.date.today()

        report = restaurant_activity_report(self.company, date_from=today, date_to=today)
        self.assertEqual(len(report["days"]), 1)
        self.assertEqual(Decimal(report["totals"]["net_subtotal"]), Decimal("-200"))
        self.assertEqual(Decimal(report["ledger"]["revenue"]), Decimal("-200"))
        self.assertEqual(report["ledger"]["revenue_difference"], "0.00")
        self.assertTrue(report["matches_ledger"])

    def test_cancel_only_period_has_zero_orders_and_negative_money(self):
        """فترة فيها الإلغاء بس: العدد صفر لا سالب، والمبلغ بإشارة الدفتر."""
        order_id = self._paid_order()
        self._shift_receipt(order_id, 10)
        self._cancel(order_id)
        today = datetime.date.today()

        report = restaurant_activity_report(self.company, date_from=today, date_to=today)
        day = report["days"][0]
        self.assertEqual(day["orders"], 0)
        self.assertEqual(day["cancelled"], 1)
        # العدد لا ينزل تحت الصفر — والمبلغ يفضل بإشارته كما في الأستاذ.
        self.assertEqual(day["net_orders"], 0)
        self.assertEqual(Decimal(day["net_total"]), Decimal("-228.00"))
        self.assertEqual(day["average_ticket"], "0.00")
        self.assertEqual(report["totals"]["net_orders"], 0)
        self.assertEqual(Decimal(report["totals"]["net_total"]), Decimal("-228.00"))
        self.assertEqual(report["totals"]["average_ticket"], "0.00")
        # صف الصنف يعلن أن ما فيه إلغاء لا بيع.
        self.assertEqual(report["by_category"][0]["reduced_by"], "إلغاء")
        self.assertTrue(report["matches_ledger"])

    def test_category_share_nets_out_cancelled_orders(self):
        order_id = self._paid_order()
        self._cancel(order_id)

        report = restaurant_activity_report(self.company)
        self.assertEqual(Decimal(report["by_category"][0]["subtotal"]), Decimal("0"))
        self.assertEqual(Decimal(report["by_category"][0]["quantity"]), Decimal("0"))
        self.assertEqual(Decimal(report["totals"]["net_subtotal"]), Decimal("0"))
