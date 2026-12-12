"""اختبارات موديول المطعم — موديول مثال (SM-07).

المطعم مسجَّل في modules/registry.py كموديول مثال، وطلباته لا تُنشئ قيودًا
محاسبية. الاختبارات تُثبّت ذلك في الكود وفي الـ API، حتى لا تبدو واجهة
الطلبات وكأنها تُرحّل إلى دفتر الأستاذ.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.registry import ACTIVITIES, REGISTRY_BY_CODE
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from restaurant.models import RestaurantOrder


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
    return company, branch, user


class RestaurantDemoModuleTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_registry_declares_restaurant_as_demo(self):
        self.assertTrue(REGISTRY_BY_CODE["restaurant"].get("is_demo"))
        activity = next(a for a in ACTIVITIES if a["code"] == "restaurant")
        self.assertTrue(activity.get("is_demo"))
        self.assertIn("مثال", activity["name_ar"])

    def test_modules_api_declares_restaurant_as_demo(self):
        resp = self.client.get("/api/modules/available/")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = {row["code"]: row for row in resp.data}
        self.assertTrue(rows["restaurant"]["is_demo"])
        # موديول حقيقي لا يُعلَّم كمثال.
        self.assertFalse(rows["retail"]["is_demo"])

    def test_activity_api_declares_demo_flag(self):
        resp = self.client.get("/api/modules/activities/")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = {row["code"]: row for row in resp.data}
        self.assertTrue(rows["restaurant"]["is_demo"])
        self.assertFalse(rows["retail"]["is_demo"])

    def test_paid_order_creates_no_journal_entry(self):
        # الإنشاء لا يبدأ بحالة نهائية (PAID ممنوعة في perform_create)،
        # فالطلب يُنشأ قيد الانتظار ثم يُنتقل إلى مدفوع — والغرض الأصلي
        # للاختبار باقٍ: PAID لا يُرحّل أي قيد.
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
        self.assertEqual(JournalEntry.objects.count(), before, "لا قيد محاسبي من طلب مطعم")
        self.assertTrue(resp.data["is_demo"])
        self.assertIn("لا يُنشئ قيدًا محاسبيًا", resp.data["accounting_note"])

    def test_status_change_to_paid_posts_nothing(self):
        order = RestaurantOrder.objects.create(
            company=self.company,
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
        self.assertEqual(JournalEntry.objects.count(), before)
        order.refresh_from_db()
        self.assertEqual(order.status, RestaurantOrder.Status.PAID)
        # لا علاقة محاسبية على النموذج أصلًا.
        field_names = {f.name for f in RestaurantOrder._meta.get_fields()}
        self.assertFalse({"journal_entry", "journal", "invoice"} & field_names)
