"""المطعم: خزينة القبض المختارة صراحةً يجب أن تطابق طريقة الدفع.

العيب: `_branch_treasury` كانت تفحص شركة الخزينة وفرعها وعملتها ونشاطها، ولا
تفحص نوعها. فطلب بطاقة/منصة على صندوق نقدي يُقبض في الدرج: نقدية في الصندوق
بدل البنك، وعمولة دفع على عملية «نقدي»، وفرق في الإقفال اليومي للخزينة.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from restaurant.models import MenuItem, RestaurantOrder
from restaurant.tests import make_company
from treasury.models import TreasuryAccount

ORDERS_URL = "/api/restaurant/orders/"


class RestaurantTreasuryKindTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.cash = TreasuryAccount.objects.get(company=cls.company, branch=cls.branch)
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك المطعم",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cola = MenuItem.objects.create(company=self.company, name="كولا", price=Decimal("100"))

    def _order(self, payment_method, treasury):
        resp = self.client.post(
            ORDERS_URL,
            {
                "table_number": "T1",
                "payment_method": payment_method,
                "payment_treasury": treasury.pk,
                "lines": [{"menu_item": self.cola.pk, "quantity": "1", "unit_price": "100", "tax_rate": "14"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return RestaurantOrder.objects.get(pk=resp.data["id"])

    def _pay(self, order):
        return self.client.patch(f"{ORDERS_URL}{order.pk}/", {"status": "PAID"}, format="json")

    def test_card_order_on_the_cash_drawer_is_refused(self):
        order = self._order(RestaurantOrder.PaymentMethod.CARD, self.cash)
        resp = self._pay(order)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("بنكي", str(resp.data))
        order.refresh_from_db()
        self.assertIsNone(order.treasury_transaction_id)
        self.assertNotEqual(order.status, RestaurantOrder.Status.PAID)

    def test_cash_order_on_a_bank_account_is_refused(self):
        order = self._order(RestaurantOrder.PaymentMethod.CASH, self.bank)
        resp = self._pay(order)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("صندوق", str(resp.data))
        order.refresh_from_db()
        self.assertIsNone(order.treasury_transaction_id)

    def test_card_order_on_the_bank_account_posts(self):
        """الانحدار: البطاقة على البنك تُقبض في البنك كما كانت."""
        order = self._order(RestaurantOrder.PaymentMethod.CARD, self.bank)
        resp = self._pay(order)
        self.assertEqual(resp.status_code, 200, resp.content)
        order.refresh_from_db()
        self.assertEqual(order.treasury_transaction.treasury_account_id, self.bank.pk)
