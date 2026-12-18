"""بندان ٢/٨ و٢/٩ — تقرير ١٧ ديسمبر.

٨: تعديل تسوية مسودة إقرار كان يعيد حساب الصافي بلا «حركات أخرى على 2100
   داخل الفترة»، فيُحفظ 1,500 بدل 2,000.
٩: ضريبة طلب المطعم (28) في إقرار الشهر لكنها غائبة من تفصيلة الأكواد.
"""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase
from restaurant.models import MenuItem
from restaurant.tests import make_company
from rest_framework.test import APIClient

from tax.models import VatReturn
from tax.services import vat_by_code

ORDERS_URL = "/api/restaurant/orders/"


class VatDraftAdjustmentKeepsOtherMovementsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        today = datetime.date.today()
        self.start = today.replace(day=1)
        self.end = today.replace(day=calendar.monthrange(today.year, today.month)[1])
        self.vat = VatReturn.objects.create(
            company=self.company,
            period_start=self.start,
            period_end=self.end,
            output_tax=Decimal("1500"),
            input_tax=Decimal("0"),
            opening_balance=Decimal("0"),
            other_movements=Decimal("500"),
            adjustment=Decimal("0"),
            net_payable=Decimal("2000"),
            created_by=self.user,
        )

    def test_editing_the_adjustment_keeps_other_movements_in_the_net(self):
        resp = self.client.patch(f"/api/tax/vat-returns/{self.vat.pk}/", {"adjustment": "0"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.vat.refresh_from_db()
        # 1,500 مخرجات + 500 حركات أخرى = 2,000.
        self.assertEqual(self.vat.net_payable, Decimal("2000.00"))


class RestaurantTaxInCodeBreakdownTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cola = MenuItem.objects.create(company=self.company, name="كولا", price=Decimal("100"))
        today = datetime.date.today()
        self.start = today.replace(day=1)
        self.end = today.replace(day=calendar.monthrange(today.year, today.month)[1])

    def test_restaurant_tax_row_is_in_the_breakdown(self):
        resp = self.client.post(
            ORDERS_URL,
            {
                "table_number": "V9",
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
        breakdown = vat_by_code(self.company, self.start, self.end)
        rows = {row["name"]: row for row in breakdown["output"]["rows"]}
        self.assertIn("طلبات مطعم", rows)
        self.assertEqual(Decimal(rows["طلبات مطعم"]["tax"]), Decimal("28"))
        self.assertEqual(Decimal(breakdown["output"]["total_tax"]), Decimal("28"))
