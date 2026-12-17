"""إلغاء طلب مطعم مدفوع (قرار ١٧ ديسمبر).

الطلب المدفوع كان ممنوع الإلغاء بالتصميم: PAID نهائية والحذف ممنوع، فالنقد
والإيراد والضريبة يفضلوا معترف بهم بلا مسار عكس. الإلغاء بقى يعكس القبض
بقيد واحد على **نفس** خزينة الفرع، بسبب إلزامي، وبشرط ألا يكون على الطلب
مرتجع وأن تكون الفترة المحاسبية لتاريخ القبض مفتوحة.
"""

from decimal import Decimal

from accounting.models import JournalLine
from audit.models import AuditLog
from accounting.services import get_account
from core.models import Branch, FiscalYear
from restaurant.models import MenuItem, RestaurantOrder
from restaurant.tests import make_company
from rest_framework.test import APIClient
from django.test import TestCase
from treasury.models import TreasuryAccount

ORDERS_URL = "/api/restaurant/orders/"


class CancelPaidOrderTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.treasury = TreasuryAccount.objects.get(company=self.company, branch=self.branch)
        self.cola = MenuItem.objects.create(company=self.company, name="كولا", price=Decimal("100"))
        self.bread = MenuItem.objects.create(company=self.company, name="عيش", price=Decimal("50"))

    # -------------------------------------------------------------- مساعدات
    def _paid_order(self, table="T1"):
        resp = self.client.post(
            ORDERS_URL,
            {
                "table_number": table,
                "lines": [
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
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order_id = resp.data["id"]
        paid = self.client.patch(f"{ORDERS_URL}{order_id}/", {"status": "PAID"}, format="json")
        self.assertEqual(paid.status_code, 200, paid.content)
        return order_id

    def _cancel(self, order_id, reason="العميل ألغى بعد الدفع", **extra):
        body = {"reason": reason}
        body.update(extra)
        return self.client.post(f"{ORDERS_URL}{order_id}/cancel/", body, format="json")

    def _gl(self, code):
        account = get_account(self.company, code)
        lines = JournalLine.objects.filter(account=account)
        debit = sum((line.debit for line in lines), Decimal("0"))
        credit = sum((line.credit for line in lines), Decimal("0"))
        return debit - credit

    def _balance(self):
        self.treasury.refresh_from_db()
        return self.treasury.current_balance

    # --------------------------------------------------------------- الاختبارات
    def test_cancel_returns_the_cash_and_reverses_revenue_and_tax(self):
        before = self._balance()
        order_id = self._paid_order()
        self.assertEqual(self._balance(), before + Decimal("278"))
        resp = self._cancel(order_id)
        self.assertEqual(resp.status_code, 200, resp.content)
        order = RestaurantOrder.objects.get(pk=order_id)
        self.assertEqual(order.status, RestaurantOrder.Status.CANCELLED)
        self.assertEqual(order.cancellation_reason, "العميل ألغى بعد الدفع")
        self.assertIsNotNone(order.cancelled_at)
        self.assertIsNotNone(order.cancellation_transaction_id)
        # الخزينة رجعت لرصيدها قبل الطلب، والإيراد والضريبة صفر.
        self.assertEqual(self._balance(), before)
        self.assertEqual(self._gl("4000"), Decimal("0.00"))
        self.assertEqual(self._gl("2100"), Decimal("0.00"))
        # اسم خزينة القبض يظهر للشاشة في نفس الاستجابة.
        self.assertEqual(resp.data["treasury_account_name"], self.treasury.name)
        # أثر تدقيق واحد بسبب الإلغاء وحركة العكس.
        event = AuditLog.objects.filter(resource_type="restaurant_order", object_id=order_id, action="cancel").first()
        self.assertIsNotNone(event)
        self.assertEqual(event.details["reason"], "العميل ألغى بعد الدفع")
        self.assertEqual(event.details["treasury_transaction"], order.cancellation_transaction_id)

    def test_cancel_refused_when_the_order_has_a_partial_return(self):
        order_id = self._paid_order()
        order = RestaurantOrder.objects.get(pk=order_id)
        line = order.lines.get(menu_item=self.cola)
        returned = self.client.post(
            f"{ORDERS_URL}{order_id}/returns/",
            {"lines": [{"line": line.pk, "quantity": "1"}]},
            format="json",
        )
        self.assertEqual(returned.status_code, 200, returned.content)
        balance_before = self._balance()
        resp = self._cancel(order_id)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مرتجع", str(resp.content, "utf-8"))
        order.refresh_from_db()
        self.assertEqual(order.status, RestaurantOrder.Status.PARTIALLY_RETURNED)
        self.assertEqual(self._balance(), balance_before)

    def test_cancel_reverses_from_the_order_branch_treasury(self):
        other_branch = Branch.objects.create(company=self.company, name="فرع تاني", is_main=False)
        other_treasury = TreasuryAccount.objects.create(
            company=self.company,
            name="خزينة الفرع التاني",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=other_branch,
        )
        before = self._balance()
        order_id = self._paid_order(table="B1")
        resp = self._cancel(order_id)
        self.assertEqual(resp.status_code, 200, resp.content)
        order = RestaurantOrder.objects.get(pk=order_id)
        self.assertEqual(order.cancellation_transaction.treasury_account_id, self.treasury.pk)
        self.assertEqual(self._balance(), before)
        other_treasury.refresh_from_db()
        self.assertEqual(other_treasury.current_balance, Decimal("0.00"))

    def test_double_cancel_refused(self):
        order_id = self._paid_order()
        self.assertEqual(self._cancel(order_id).status_code, 200)
        resp = self._cancel(order_id)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("ملغى", str(resp.content, "utf-8"))

    def test_cancel_refused_when_the_receipt_period_is_closed(self):
        order_id = self._paid_order()
        FiscalYear.objects.filter(company=self.company).update(is_closed=True)
        balance_before = self._balance()
        resp = self._cancel(order_id)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مقفلة", str(resp.content, "utf-8"))
        order = RestaurantOrder.objects.get(pk=order_id)
        self.assertEqual(order.status, RestaurantOrder.Status.PAID)
        self.assertIsNone(order.cancellation_transaction_id)
        self.assertEqual(self._balance(), balance_before)

    def test_cancel_requires_a_reason(self):
        order_id = self._paid_order()
        resp = self._cancel(order_id, reason="   ")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("سبب", str(resp.content, "utf-8"))
        order = RestaurantOrder.objects.get(pk=order_id)
        self.assertEqual(order.status, RestaurantOrder.Status.PAID)
        self.assertIsNone(order.cancellation_transaction_id)
