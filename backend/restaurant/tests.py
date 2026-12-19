"""اختبارات موديول المطعم — موديول مثال (SM-07).

المطعم مسجَّل في modules/registry.py كموديول مثال. الإنشاء لا يُنشئ قيدًا،
أما الانتقال إلى «مدفوع» فيُرحّل قبض خزينة للفرع بقيده مرة واحدة
(مدين الخزينة / دائن إيرادات المبيعات 4000). الاختبارات تُثبّت الحالتين.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.registry import ACTIVITIES, REGISTRY_BY_CODE
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from restaurant.models import RestaurantOrder
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name="شركة المطعم")
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "restaurant")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin-restaurant",
        password="pass1234",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    # خزينة نقدية للفرع: لازمة لترحيل «مدفوع».
    TreasuryAccount.objects.create(
        company=company,
        name="خزينة المطعم",
        kind=TreasuryAccount.Kind.CASH,
        account=get_account(company, "1000"),
        branch=branch,
    )
    return company, branch, user


class RestaurantDemoModuleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_registry_declares_restaurant_as_a_real_activity(self):
        # restaurant is a full activity now: it posts sales, VAT and treasury
        # (deep review section 1) — it is no longer an example module.
        # RES-1: it does NOT post COGS or touch stock.
        self.assertFalse(REGISTRY_BY_CODE["restaurant"].get("is_demo"))
        activity = next(a for a in ACTIVITIES if a["code"] == "restaurant")
        self.assertFalse(activity.get("is_demo"))
        self.assertNotIn("مثال", activity["name_ar"])

    def test_modules_api_does_not_mark_restaurant_as_demo(self):
        # restaurant posts real accounting (section 1) — no demo flag.
        resp = self.client.get("/api/modules/available/")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = {row["code"]: row for row in resp.data}
        self.assertFalse(rows["restaurant"].get("is_demo"))
        self.assertFalse(rows["retail"]["is_demo"])

    def test_activity_api_does_not_mark_restaurant_as_demo(self):
        resp = self.client.get("/api/modules/activities/")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = {row["code"]: row for row in resp.data}
        self.assertFalse(rows["restaurant"].get("is_demo"))
        self.assertFalse(rows["retail"]["is_demo"])

    def test_paid_order_posts_receipt_and_journal_once(self):
        # الإنشاء لا يبدأ بحالة نهائية (PAID ممنوعة في perform_create)،
        # فالطلب يُنشأ قيد الانتظار ثم يُنتقل إلى مدفوع — والانتقال
        # يُنشئ قبض خزينة بقيده مرة واحدة.
        before = JournalEntry.objects.count()
        resp = self.client.post(
            "/api/restaurant/orders/",
            {
                "table_number": "7",
                "total_amount": "250.00",
                "notes": "طلب تجريبي",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        paid = self.client.patch(
            f"/api/restaurant/orders/{resp.data['id']}/",
            {"status": RestaurantOrder.Status.PAID},
            format="json",
        )
        self.assertEqual(paid.status_code, 200, paid.content)
        self.assertEqual(JournalEntry.objects.count(), before + 1, "مدفوع يُرحّل قيدًا واحدًا")
        order = RestaurantOrder.objects.get(pk=resp.data["id"])
        self.assertIsNotNone(order.treasury_transaction_id)
        self.assertTrue(resp.data["is_demo"])
        self.assertIn("قبض خزينة", resp.data["accounting_note"])

    def test_status_change_to_paid_posts_receipt(self):
        # الفرع إلزامي للقبض: الطلب بلا فرع لا يُقبض له (تغيير مقصود
        # ١٦ ديسمبر — كان يقبض من خزينة أي فرع).
        order = RestaurantOrder.objects.create(
            company=self.company,
            branch=self.branch,
            table_number="3",
            status=RestaurantOrder.Status.SERVED,
            total_amount=Decimal("120.00"),
        )
        before = JournalEntry.objects.count()
        resp = self.client.patch(
            f"/api/restaurant/orders/{order.pk}/",
            {"status": RestaurantOrder.Status.PAID},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(JournalEntry.objects.count(), before + 1)
        order.refresh_from_db()
        self.assertEqual(order.status, RestaurantOrder.Status.PAID)
        self.assertIsNotNone(order.treasury_transaction_id)
