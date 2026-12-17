"""ضريبة المطعم داخل إقرار الشهر نفسه (بند ٢ من مراجعة ١٧ ديسمبر).

طلب المطعم المدفوع يرحّل ضريبته على 2100 مع قبض الخزينة، لكن الإقرار لم
يكن يقرأ المطعم أصلًا: لا يظهر في شهره، ويبقى في رصيد 2100 فيدخل إقرار
الشهر التالي افتتاحيًا — فتظهر ضريبته في الشهر التالي دائمًا.

الآن تُجمَّع ضريبة الطلبات المدفوعة في شهر تاريخ قبضها (تاريخ قيد 2100
نفسه) وضريبة المرتجعات في شهر تاريخ المرتجع، فتطابق شهور الإقرار رصيد
2100 شهرًا بشهر.
"""

import datetime
from decimal import Decimal
from unittest.mock import patch

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import EFFECTIVE_STATUSES, get_account
from core.models import FiscalYear
from core.services import create_fiscal_year
from reports.services import sales_tax
from restaurant.models import MenuItem, RestaurantOrder
from restaurant.tests import make_company
from tax.services import vat_by_code, vat_preview

ORDERS_URL = "/api/restaurant/orders/"


def ensure_fiscal_year(company, year):
    if not FiscalYear.objects.filter(company=company, start_date__year=year).exists():
        create_fiscal_year(company, year)


class RestaurantVatMonthTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        ensure_fiscal_year(self.company, 2027)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cola = MenuItem.objects.create(company=self.company, name="كولا", price=Decimal("100"))

    def _pay_order(self, day, quantity="2", unit_price="100", tax_rate="14"):
        """طلب يُدفع في يوم محدَّد — تاريخ القبض هو تاريخ ترحيل الضريبة."""
        with patch("restaurant.services.timezone.localdate", return_value=day):
            resp = self.client.post(
                ORDERS_URL,
                {
                    "table_number": "T1",
                    "lines": [
                        {
                            "menu_item": self.cola.pk,
                            "quantity": quantity,
                            "unit_price": unit_price,
                            "tax_rate": tax_rate,
                        }
                    ],
                },
                format="json",
            )
            self.assertEqual(resp.status_code, 201, resp.content)
            paid = self.client.patch(f"{ORDERS_URL}{resp.data['id']}/", {"status": "PAID"}, format="json")
            self.assertEqual(paid.status_code, 200, paid.content)
        return RestaurantOrder.objects.get(pk=resp.data["id"])

    def _return(self, order, day, quantity="1"):
        line = order.lines.first()
        with patch("restaurant.services.timezone.localdate", return_value=day):
            resp = self.client.post(
                f"{ORDERS_URL}{order.pk}/returns/",
                {"lines": [{"line": line.pk, "quantity": quantity}], "reason": "طبق مرتجع"},
                format="json",
            )
        self.assertEqual(resp.status_code, 200, resp.content)

    def _month(self, year, month):
        first = datetime.date(year, month, 1)
        last = datetime.date(year, month, 28 if month == 2 else 30)
        while (last + datetime.timedelta(days=1)).month == month:
            last += datetime.timedelta(days=1)
        return first, last

    def _vat_credit_through(self, day):
        account = get_account(self.company, "2100")
        agg = JournalLine.objects.filter(
            entry__company=self.company,
            entry__status__in=EFFECTIVE_STATUSES,
            entry__entry_date__lte=day,
            account=account,
        ).aggregate(credit=Sum("credit"), debit=Sum("debit"))
        return (agg["credit"] or Decimal("0")) - (agg["debit"] or Decimal("0"))

    def test_paid_order_tax_is_in_its_own_month(self):
        self._pay_order(datetime.date(2027, 1, 20))
        jan = sales_tax(self.company, *self._month(2027, 1))
        self.assertEqual(Decimal(jan["output"]["restaurant_tax"]), Decimal("28.00"))
        self.assertEqual(Decimal(jan["output"]["net_output_tax"]), Decimal("28.00"))
        monthly = {row["month"]: row for row in jan["monthly"]}
        self.assertEqual(Decimal(monthly["2027-01"]["output_tax"]), Decimal("28.00"))
        # لا يتسرب لشهر آخر: ديسمبر ٢٠٢٦ وفبراير ٢٠٢٧ بلا ضريبة مطعم.
        self.assertEqual(Decimal(sales_tax(self.company, *self._month(2026, 12))["output"]["net_output_tax"]), 0)
        self.assertEqual(Decimal(sales_tax(self.company, *self._month(2027, 2))["output"]["net_output_tax"]), 0)

    def test_tax_follows_the_receipt_date_across_a_month_boundary(self):
        """طلب آخر يوم في الشهر وطلب أول يوم في التالي: كل واحد في شهره."""
        self._pay_order(datetime.date(2027, 1, 31))
        self._pay_order(datetime.date(2027, 2, 1))
        jan = sales_tax(self.company, *self._month(2027, 1))
        feb = sales_tax(self.company, *self._month(2027, 2))
        self.assertEqual(jan["output"]["restaurant_orders"], 1)
        self.assertEqual(Decimal(jan["output"]["restaurant_tax"]), Decimal("28.00"))
        self.assertEqual(feb["output"]["restaurant_orders"], 1)
        self.assertEqual(Decimal(feb["output"]["restaurant_tax"]), Decimal("28.00"))
        jan_months = [row["month"] for row in jan["monthly"] if Decimal(row["output_tax"]) != 0]
        feb_months = [row["month"] for row in feb["monthly"] if Decimal(row["output_tax"]) != 0]
        self.assertEqual(jan_months, ["2027-01"])
        self.assertEqual(feb_months, ["2027-02"])

    def test_return_tax_is_deducted_in_the_return_month(self):
        order = self._pay_order(datetime.date(2027, 1, 10))
        self._return(order, datetime.date(2027, 1, 25))
        jan = sales_tax(self.company, *self._month(2027, 1))
        self.assertEqual(jan["output"]["restaurant_returns"], 1)
        # الإشارة سالبة: المرتجع يُخصم من ضريبة الشهر بعد تثبيت قراءته من
        # الدفتر داخل شهره (نفس ما يثبته tests_dec17_restaurant_ledger_keys).
        self.assertEqual(Decimal(jan["output"]["restaurant_returns_tax"]), Decimal("-14.00"))
        self.assertEqual(Decimal(jan["output"]["net_output_tax"]), Decimal("14.00"))

    def test_vat_return_matches_the_2100_balance_of_the_month(self):
        """الإقرار الشهري يطابق رصيد 2100: لا فرق يرحّل للشهر التالي."""
        self._pay_order(datetime.date(2027, 1, 20))
        jan_first, jan_last = self._month(2027, 1)
        preview = vat_preview(self.company, jan_first, jan_last)
        self.assertEqual(Decimal(preview["output_tax"]), Decimal("28.00"))
        self.assertEqual(Decimal(preview["net_payable"]), self._vat_credit_through(jan_last))

    def test_by_code_has_a_restaurant_row(self):
        self._pay_order(datetime.date(2027, 1, 20))
        breakdown = vat_by_code(self.company, *self._month(2027, 1))
        rows = [row for row in breakdown["output"]["rows"] if row["name"] == "طلبات مطعم"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(Decimal(rows[0]["tax"]), Decimal("28.00"))
        self.assertEqual(Decimal(breakdown["output"]["net_tax"]), Decimal("28.00"))
