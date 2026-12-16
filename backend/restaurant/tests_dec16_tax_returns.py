"""ضريبة البنود والمرتجع الجزئي وربط الطلب بفرعه (تقرير ١٦ ديسمبر — ٣/١١).

الطلب كان إجماليه رقمًا مكتوبًا يدويًا بلا بنود: لا ضريبة على بنوده ولا
ترجيع صنف بعينه، والطلب بلا فرع كان يُقبض من خزينة أول فرع في الشركة.
القرار: ضريبة على البنود (٤٠٠٠ قبل الضريبة + ٢١٠٠ ضريبة)، مرتجع جزئي
بالكميات من نفس خزينة القبض، والطلب مربوط بفرعه.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import get_account
from restaurant.models import MenuItem, RestaurantOrder, RestaurantOrderReturn
from restaurant.tests import make_company
from treasury.models import TreasuryAccount, TreasuryTransaction

ORDERS_URL = "/api/restaurant/orders/"


class RestaurantTaxAndReturnTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.treasury = TreasuryAccount.objects.get(company=self.company, branch=self.branch)
        self.cola = MenuItem.objects.create(company=self.company, name="كولا", price=Decimal("100"))
        self.bread = MenuItem.objects.create(company=self.company, name="عيش", price=Decimal("50"))

    def _create_order(self, lines, table="T1"):
        return self.client.post(ORDERS_URL, {"table_number": table, "lines": lines}, format="json")

    def _pay(self, order_id):
        return self.client.patch(f"{ORDERS_URL}{order_id}/", {"status": "PAID"}, format="json")

    def _gl(self, code):
        account = get_account(self.company, code)
        lines = JournalLine.objects.filter(account=account)
        debit = sum((line.debit for line in lines), Decimal("0"))
        credit = sum((line.credit for line in lines), Decimal("0"))
        return debit - credit

    def _balance(self):
        self.treasury.refresh_from_db()
        return self.treasury.current_balance

    def test_paid_order_posts_revenue_and_item_tax(self):
        resp = self._create_order(
            [
                {
                    "menu_item": self.cola.pk,
                    "description": "كولا",
                    "quantity": "2",
                    "unit_price": "100",
                    "tax_rate": "14",
                },
                {
                    "menu_item": self.bread.pk,
                    "description": "عيش",
                    "quantity": "1",
                    "unit_price": "50",
                    "tax_rate": "0",
                },
            ]
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["subtotal"]), Decimal("250"))
        self.assertEqual(Decimal(resp.data["tax_total"]), Decimal("28"))
        before = self._balance()
        paid = self._pay(resp.data["id"])
        self.assertEqual(paid.status_code, 200, paid.content)
        order = RestaurantOrder.objects.get(pk=resp.data["id"])
        self.assertEqual(order.subtotal, Decimal("250.00"))
        self.assertEqual(order.tax_total, Decimal("28.00"))
        self.assertEqual(order.total_amount, Decimal("278.00"))
        self.assertEqual(self._gl("4000"), Decimal("-250.00"))
        self.assertEqual(self._gl("2100"), Decimal("-28.00"))
        self.assertEqual(self._balance(), before + Decimal("278"))
        txn = order.treasury_transaction
        self.assertEqual(txn.kind, TreasuryTransaction.Kind.RECEIPT)
        self.assertEqual(txn.treasury_account.branch_id, self.branch.pk)

    def test_partial_return_reverses_its_share_only(self):
        resp = self._create_order(
            [
                {
                    "menu_item": self.cola.pk,
                    "description": "كولا",
                    "quantity": "2",
                    "unit_price": "100",
                    "tax_rate": "14",
                },
                {
                    "menu_item": self.bread.pk,
                    "description": "عيش",
                    "quantity": "1",
                    "unit_price": "50",
                    "tax_rate": "0",
                },
            ]
        )
        order_id = resp.data["id"]
        self._pay(order_id)
        order = RestaurantOrder.objects.get(pk=order_id)
        cola_line = order.lines.get(menu_item=self.cola)
        before = self._balance()

        returned = self.client.post(
            f"{ORDERS_URL}{order_id}/returns/",
            {"lines": [{"line": cola_line.pk, "quantity": "1"}], "reason": "طبق مرتجع"},
            format="json",
        )
        self.assertEqual(returned.status_code, 200, returned.content)
        order.refresh_from_db()
        self.assertEqual(order.status, RestaurantOrder.Status.PARTIALLY_RETURNED)
        document = RestaurantOrderReturn.objects.get(order=order)
        self.assertEqual(document.subtotal, Decimal("100.00"))
        self.assertEqual(document.tax_total, Decimal("14.00"))
        self.assertEqual(document.total, Decimal("114.00"))
        self.assertEqual(self._gl("4000"), Decimal("-150.00"))
        self.assertEqual(self._gl("2100"), Decimal("-14.00"))
        self.assertEqual(self._balance(), before - Decimal("114"))
        cola_line.refresh_from_db()
        self.assertEqual(cola_line.returned_quantity, Decimal("1.000"))

        too_much = self.client.post(
            f"{ORDERS_URL}{order_id}/returns/",
            {"lines": [{"line": cola_line.pk, "quantity": "2"}]},
            format="json",
        )
        self.assertEqual(too_much.status_code, 400, too_much.content)
        self.assertEqual(RestaurantOrderReturn.objects.filter(order=order).count(), 1)

        rest = self.client.post(
            f"{ORDERS_URL}{order_id}/returns/",
            {
                "lines": [
                    {"line": cola_line.pk, "quantity": "1"},
                    {"line": order.lines.get(menu_item=self.bread).pk, "quantity": "1"},
                ]
            },
            format="json",
        )
        self.assertEqual(rest.status_code, 200, rest.content)
        order.refresh_from_db()
        self.assertEqual(order.status, RestaurantOrder.Status.RETURNED)
        self.assertEqual(self._gl("4000"), Decimal("0.00"))
        self.assertEqual(self._gl("2100"), Decimal("0.00"))

        edit = self.client.patch(f"{ORDERS_URL}{order_id}/", {"notes": "تعديل"}, format="json")
        self.assertEqual(edit.status_code, 400, edit.content)

    def test_order_without_branch_cannot_be_paid(self):
        order = RestaurantOrder.objects.create(
            company=self.company,
            table_number="NB",
            status=RestaurantOrder.Status.SERVED,
            total_amount=Decimal("100.00"),
        )
        resp = self.client.patch(f"{ORDERS_URL}{order.pk}/", {"status": "PAID"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فرع", str(resp.content, "utf-8"))
        order.refresh_from_db()
        self.assertEqual(order.status, RestaurantOrder.Status.SERVED)
        self.assertIsNone(order.treasury_transaction_id)
        self.assertEqual(self._gl("4000"), Decimal("0.00"))

    def test_payment_uses_the_order_branch_treasury(self):
        from core.models import Branch

        other_branch = Branch.objects.create(company=self.company, name="فرع تاني", is_main=False)
        other_treasury = TreasuryAccount.objects.create(
            company=self.company,
            name="خزينة الفرع التاني",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=other_branch,
        )
        resp = self._create_order(
            [{"menu_item": self.bread.pk, "quantity": "2", "unit_price": "50", "tax_rate": "14"}],
            table="B1",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self._pay(resp.data["id"])
        order = RestaurantOrder.objects.get(pk=resp.data["id"])
        self.assertEqual(order.treasury_transaction.treasury_account_id, self.treasury.pk)
        other_treasury.refresh_from_db()
        self.assertEqual(other_treasury.current_balance, Decimal("0.00"))
