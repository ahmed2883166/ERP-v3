"""RES-9 (متوسط): تسريب تقريب المرتجع الجزئي — قرش في كل طلب كسري.

المرتجع كان يعيد اشتقاق نصيب الكمية من سعر الوحدة ويقرّبه لكل مرتجع على
حدة، وإجمالي الطلب مقرَّب من مجموع بنوده. فطلب بكمية كسرية يُرجَّع كاملًا
على دفعتين يعيد أقل أو أكثر من الذي رُحّل بقرش، ويبقى إيراد/ضريبة معلّقة
في الدفاتر بلا مستند. الإصلاح: آخر كمية من البند تُرجَّع بالباقي المخزَّن،
وآخر مرتجع يكمل الطلب يُضبط على باقي الطلب نفسه.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import get_account
from restaurant.models import MenuItem, RestaurantOrder
from restaurant.tests import make_company
from treasury.models import TreasuryAccount

ORDERS_URL = "/api/restaurant/orders/"


class FractionalReturnRoundingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.treasury = TreasuryAccount.objects.get(company=self.company, branch=self.branch)
        self.item = MenuItem.objects.create(company=self.company, name="قطعة", price=Decimal("0.05"))
        self.starting_balance = self.treasury.current_balance

    def _paid_order(self, lines):
        resp = self.client.post(
            ORDERS_URL,
            {"table_number": "T1", "lines": lines},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order_id = resp.data["id"]
        paid = self.client.patch(f"{ORDERS_URL}{order_id}/", {"status": "PAID"}, format="json")
        self.assertEqual(paid.status_code, 200, paid.content)
        return order_id

    def _return(self, order_id, lines):
        resp = self.client.post(f"{ORDERS_URL}{order_id}/returns/", {"lines": lines}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp

    def _gl(self, code):
        account = get_account(self.company, code)
        lines = JournalLine.objects.filter(account=account)
        return sum((line.debit - line.credit for line in lines), Decimal("0"))

    def _balance(self):
        self.treasury.refresh_from_db()
        return self.treasury.current_balance

    def test_two_partial_returns_of_one_fractional_line_reverse_the_line_exactly(self):
        order_id = self._paid_order(
            [
                {
                    "menu_item": self.item.pk,
                    "description": "قطعة",
                    "quantity": "0.5",
                    "unit_price": "0.05",
                    "tax_rate": "0",
                }
            ]
        )
        order = RestaurantOrder.objects.get(pk=order_id)
        line = order.lines.get()
        # إجمالي الطلب المخزَّن: 0.5 × 0.05 = 0.025 → 0.03 (نصف لقيمة أعلى).
        self.assertEqual(order.total_amount, Decimal("0.03"))

        self._return(order_id, [{"line": line.pk, "quantity": "0.25"}])
        self._return(order_id, [{"line": line.pk, "quantity": "0.25"}])

        order.refresh_from_db()
        self.assertEqual(order.status, RestaurantOrder.Status.RETURNED)
        refunded = sum((doc.total for doc in order.returns.all()), Decimal("0"))
        self.assertEqual(refunded, Decimal("0.03"))
        self.assertEqual(self._balance(), self.starting_balance)
        self.assertEqual(self._gl("4000"), Decimal("0.00"))

    def test_full_return_of_a_multi_line_fractional_order_reverses_the_order_exactly(self):
        order_id = self._paid_order(
            [
                {
                    "menu_item": self.item.pk,
                    "description": "قطعة أ",
                    "quantity": "0.5",
                    "unit_price": "0.05",
                    "tax_rate": "0",
                },
                {
                    "menu_item": self.item.pk,
                    "description": "قطعة ب",
                    "quantity": "0.5",
                    "unit_price": "0.05",
                    "tax_rate": "0",
                },
            ]
        )
        order = RestaurantOrder.objects.get(pk=order_id)
        lines = list(order.lines.order_by("id"))
        # مجموع البنود 0.025 + 0.025 = 0.05.
        self.assertEqual(order.total_amount, Decimal("0.05"))

        self._return(order_id, [{"line": lines[0].pk, "quantity": "0.5"}])
        self._return(order_id, [{"line": lines[1].pk, "quantity": "0.5"}])

        order.refresh_from_db()
        refunded = sum((doc.total for doc in order.returns.all()), Decimal("0"))
        self.assertEqual(refunded, Decimal("0.05"))
        self.assertEqual(self._balance(), self.starting_balance)
        self.assertEqual(self._gl("4000"), Decimal("0.00"))
