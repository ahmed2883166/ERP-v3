"""بند ٢٨ (تقرير المطعم ٦ سنوات) — خصم فوق حد السياسة يمرّ بلا اعتماد.

العيب: بند يُباع بأقل من سعر القائمة (خصم ٥٠٪) ثم دفع الطلب — ٢٠١ إنشاء
و٢٠٠ دفع بلا أي اعتماد، رغم سياسة الشركة التي تحدّ الخصم بـ٥٪.

القاعدة بعد الإصلاح: دفع طلب المطعم يمرّ ببوابة الاعتماد نفسها التي تمرّ
بها فاتورة البيع. فوق الحد: ٤٠٠ برسالة تسمّي الاعتماد؛ وطلب اعتماد معتمد
من مستخدم آخر يغطي الخصم يفتح الدفع.

بند ٤٦: تفاصيل الطلب تعرض اسم الصنف لا «صنف #١».
بند ٢٩: تفعيل نشاط المطعم يفعّل المشتريات حزمةً معه (شراء المكونات).
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from approvals.models import DiscountApprovalPolicy
from core.models import User
from modules.services import get_company_menus, is_module_active
from permissions.services import assign_role, seed_default_roles
from restaurant.models import MenuItem, RestaurantOrder
from restaurant.tests import make_company

ORDERS_URL = "/api/restaurant/orders/"
REQUESTS_URL = "/api/approvals/requests/"


class RestaurantDiscountApprovalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        roles = seed_default_roles(self.company)
        self.approver = User.objects.create_user(
            username="approver-restaurant",
            password="pass1234",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.approver, roles["admin"], self.company, self.branch)
        # سياسة الشركة: حد الخصم ٥٪ (كما في سيناريو التقرير).
        DiscountApprovalPolicy.objects.create(company=self.company, sales_max_discount_pct=Decimal("5.00"))
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.item = MenuItem.objects.create(company=self.company, name="بيتزا", price=Decimal("100"), category="أكل")

    def _create_order(self, unit_price, quantity="1"):
        return self.client.post(
            ORDERS_URL,
            {
                "table_number": "T1",
                "lines": [
                    {
                        "menu_item": self.item.pk,
                        "quantity": quantity,
                        "unit_price": unit_price,
                        "price_override_reason": "عرض خاص",
                        "tax_rate": "0",
                    }
                ],
            },
            format="json",
        )

    def _pay(self, order_id):
        return self.client.patch(f"{ORDERS_URL}{order_id}/", {"status": "PAID"}, format="json")

    def _approve_for(self, order_id, amount):
        created = self.client.post(
            REQUESTS_URL,
            {
                "doc_type": "RESTAURANT_ORDER",
                "document_id": order_id,
                "reason": "خصم ٥٠٪ على طلب",
                "requested_amount": amount,
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        submitted = self.client.post(f"{REQUESTS_URL}{created.data['id']}/submit/", {}, format="json")
        self.assertEqual(submitted.status_code, 200, submitted.content)
        self.client.force_authenticate(user=self.approver)
        approved = self.client.post(f"{REQUESTS_URL}{created.data['id']}/approve/", {}, format="json")
        self.assertEqual(approved.status_code, 200, approved.content)
        self.client.force_authenticate(user=self.user)
        return created

    def test_a_fifty_percent_discount_cannot_be_paid_without_approval(self):
        created = self._create_order("50.00")
        self.assertEqual(created.status_code, 201, created.content)

        response = self._pay(created.data["id"])

        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("اعتماد", str(response.data))
        # الطلب لم يُدفع ولم يُرحّل قبض: الحالة عادت كما كانت (معاملة واحدة).
        order = RestaurantOrder.objects.get(pk=created.data["id"])
        self.assertEqual(order.status, RestaurantOrder.Status.PENDING)
        self.assertIsNone(order.treasury_transaction_id)

    def test_an_approved_request_opens_the_payment(self):
        created = self._create_order("50.00")
        self._approve_for(created.data["id"], "50.00")

        response = self._pay(created.data["id"])

        self.assertEqual(response.status_code, 200, response.content)
        order = RestaurantOrder.objects.get(pk=created.data["id"])
        self.assertEqual(order.status, RestaurantOrder.Status.PAID)
        self.assertIsNotNone(order.treasury_transaction_id)

    def test_a_discount_within_the_policy_passes_without_approval(self):
        created = self._create_order("96.00")  # خصم ٤٪ < ٥٪

        response = self._pay(created.data["id"])

        self.assertEqual(response.status_code, 200, response.content)
        self.assertIsNotNone(RestaurantOrder.objects.get(pk=created.data["id"]).treasury_transaction_id)

    def test_the_order_detail_shows_the_item_name(self):
        created = self._create_order("100.00")

        detail = self.client.get(f"{ORDERS_URL}{created.data['id']}/")

        self.assertEqual(detail.status_code, 200, detail.content)
        self.assertEqual(detail.data["lines"][0]["menu_item_name"], "بيتزا")

    def test_activating_the_restaurant_activity_also_enables_purchasing(self):
        # بند ٢٩: المطعم يشتري مكوناته بلا تفعيل يدوي — purchasing حزمة معه.
        self.assertTrue(is_module_active(self.company, "restaurant"))
        self.assertTrue(is_module_active(self.company, "purchasing"))
        self.assertTrue(is_module_active(self.company, "retail"))


class RestaurantMenusTests(TestCase):
    """بند ٢٩ — قرار ٢٢/١٢: شاشات التجزئة تتخبى عن عميل المطعم، والمشتريات تفضل."""

    def test_retail_screens_are_hidden_but_purchasing_stays(self):
        company, _branch, _user = make_company()
        # نفس ما يفعله معالج الإعداد: النشاط المشترى يُسجَّل على الشركة.
        company.activities = ["restaurant"]
        company.save(update_fields=["activities"])
        paths = {menu["path"] for menu in get_company_menus(company)}

        self.assertIn("/purchasing/invoices", paths)
        self.assertIn("/purchasing/payments", paths)
        for hidden in ("/retail/pos", "/retail/invoices", "/retail/quotations", "/retail/products"):
            self.assertNotIn(hidden, paths)

    def test_a_retail_company_still_sees_its_own_screens(self):
        from accounting.services import seed_default_chart
        from core.services import create_company_with_setup
        from modules.services import activate_activity, activate_core_modules

        company = create_company_with_setup(name="شركة تجارة للمنيو")
        seed_default_chart(company)
        activate_core_modules(company)
        activate_activity(company, "retail")
        company.activities = ["retail"]
        company.save(update_fields=["activities"])

        paths = {menu["path"] for menu in get_company_menus(company)}

        self.assertIn("/retail/pos", paths)
        self.assertIn("/retail/invoices", paths)
