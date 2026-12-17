"""مراجعة 16 ديسمبر — القسم 6، البند 23ج (95ج): تعديل الرصيد الافتتاحي
كان يرفض قيمة سالبة في المسلسل رغم أن الإنشاء والخدمة يدعمانها
(عميل له رصيد دائن، أو مورد عليه دفعة لنا).
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from partners.models import Customer
from permissions.services import assign_role, seed_default_roles


class NegativeOpeningBalanceTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        create_fiscal_year(self.company, 2025)
        self.admin = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.admin, roles["admin"], self.company, self.branch)
        self.customer = Customer.objects.create(company=self.company, name="عميل دائن", opening_balance=Decimal("0"))
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_negative_opening_balance_is_accepted(self):
        resp = self.client.post(
            f"/api/partners/customers/{self.customer.pk}/adjust-opening-balance/",
            {"new_opening_balance": "-1500", "reason": "دفعة مقدمة من العميل"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.opening_balance, Decimal("-1500"))


class PartnerPriceListAndDuplicateNameTests(TestCase):
    """القسم 6، البندان 12 (84) و23د (95د): قائمة أسعار الشريك غير موجودة
    في API الشركاء، وتكرار اسم العميل بلا تحذير عكس المورد."""

    def setUp(self):
        from price_lists.models import PriceList

        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.admin = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.admin, roles["admin"], self.company, self.branch)
        self.sale_list = PriceList.objects.create(company=self.company, name="قائمة بيع", kind="SALE")
        self.purchase_list = PriceList.objects.create(company=self.company, name="قائمة شراء", kind="PURCHASE")
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_customer_accepts_a_sale_price_list(self):
        resp = self.client.post(
            "/api/partners/customers/",
            {"name": "عميل بقائمة", "price_list": self.sale_list.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        customer = Customer.objects.get(pk=resp.data["id"])
        self.assertEqual(customer.price_list_id, self.sale_list.pk)

    def test_customer_rejects_a_purchase_price_list(self):
        resp = self.client.post(
            "/api/partners/customers/",
            {"name": "عميل بقائمة غلط", "price_list": self.purchase_list.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("price_list", resp.data)

    def test_duplicate_customer_name_needs_confirmation(self):
        Customer.objects.create(company=self.company, name="شركة النور")
        resp = self.client.post("/api/partners/customers/", {"name": "شركة النور"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("name", resp.data)
        resp = self.client.post(
            "/api/partners/customers/",
            {"name": "شركة النور", "confirm_duplicate_name": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
