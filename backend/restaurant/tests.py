"""اختبارات موديول المطعم — نشاط حقيقي بلا مخزون ولا تكلفة بضاعة (RES-1).

المطعم مسجَّل في modules/registry.py كنشاط كامل (is_demo=False): الإنشاء
لا يُنشئ قيدًا، أما الانتقال إلى «مدفوع» فيُرحّل قبض خزينة للفرع بقيده مرة
واحدة (مدين الخزينة / دائن إيرادات المبيعات 4000 + ضريبة 2100). لا مخزون
ولا وصفات ولا قيد تكلفة بضاعة (5000): الاختبارات تُثبّت الحالتين، وتمنع
عودة ادعاء COGS.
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
from restaurant.reports import restaurant_activity_report
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name="شركة المطعم")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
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
        # restaurant is a full activity now: it posts sales, VAT and treasury —
        # no COGS and no inventory (RES-1). It is no longer an example module.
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
        self.assertFalse(resp.data["is_demo"])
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


class RestaurantNoCogsTests(TestCase):
    """RES-1 — لا مخزون ولا وصفات، فلا تكلفة بضاعة ولا هامش.

    الادعاء الكاذب أسوأ من الغياب: رقم تكلفة غير محسوب يعطي هامشًا وهميًا
    يبني عليه المحاسب قرارًا. الاختبارات تحرس ثلاث نقاط: القيد لا يمسّ 5000
    (تكلفة البضاعة) ولا 1200 (المخزون)، وتقرير النشاط يقول صراحةً إن التكلفة
    غير محتسبة وبلا أي عمود هامش، وبيان الموديول في الكتالوج لا يعود يدّعي
    COGS. الوصفات (BOM) والخصم من المخزون ميزة مؤجلة، لا تُبنى هنا.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _paid_order_with_lines(self):
        resp = self.client.post(
            "/api/restaurant/orders/",
            {
                "table_number": "R1",
                "lines": [
                    {"description": "كولا", "quantity": "2", "unit_price": "100", "tax_rate": "14"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        paid = self.client.patch(f"/api/restaurant/orders/{resp.data['id']}/", {"status": "PAID"}, format="json")
        self.assertEqual(paid.status_code, 200, paid.content)
        return RestaurantOrder.objects.get(pk=resp.data["id"])

    def test_paid_order_posts_no_cogs_and_no_inventory(self):
        order = self._paid_order_with_lines()
        codes = set(order.treasury_transaction.journal_entry.lines.values_list("account__code", flat=True))
        # القيد كما هو: خزينة الفرع / إيراد 4000 + ضريبة 2100 — لا سطر تكلفة.
        self.assertEqual(codes, {"1000", "4000", "2100"})
        self.assertNotIn("5000", codes, "تكلفة البضاعة لا تُرحَّل: لا مخزون ولا وصفات")
        self.assertNotIn("1200", codes, "لا حركة مخزون من طلب مطعم")

    def test_activity_report_states_cost_is_not_computed(self):
        self._paid_order_with_lines()
        report = restaurant_activity_report(self.company)
        self.assertFalse(report["cogs_computed"])
        self.assertIn("غير محتسبة", report["cost_note"])
        # لا هامش ولا تكلفة في أي مستوى من التقرير — لا رقم يُبنى عليه قرار.
        for payload in (report, report["totals"]):
            for key in ("cogs", "gross_profit", "margin", "gross_margin_pct"):
                self.assertNotIn(key, payload)

    def test_module_metadata_does_not_claim_cogs(self):
        description = REGISTRY_BY_CODE["restaurant"]["description_ar"]
        self.assertIn("بلا مخزون", description)
        self.assertNotIn("وتكلفة بضاعة", description)
        activity = next(a for a in ACTIVITIES if a["code"] == "restaurant")
        self.assertIn("بلا مخزون", activity["description_ar"])
        self.assertNotIn("وتكلفة بضاعة", activity["description_ar"])
