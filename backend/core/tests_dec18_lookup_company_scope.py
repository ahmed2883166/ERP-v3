"""L-015 (فحص): القوائم المرجعية اللي شاشات البيع بتقراها.

السؤال: هل تمرير `?company=<شركة تانية>` يرجّع صفوف شركة أخرى؟
النتيجة المتوقعة: لا — كل قائمة تُفلتر على شركة المستخدم.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from core.services import create_company_with_setup
from core.testing import unique_company_name
from partners.services import create_customer_with_opening
from retail.models import Product
from retail.tests import make_company
from treasury.models import TreasuryAccount


class LookupCompanyScopeProbeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.other = create_company_with_setup(name=unique_company_name())
        from accounting.services import seed_default_chart

        seed_default_chart(cls.other)
        cls.other_branch = cls.other.branches.filter(is_main=True).first()
        cls.other_customer = create_customer_with_opening(
            company=cls.other, name="عميل الشركة التانية", opening_balance=0
        )
        cls.other_product = Product.objects.create(
            company=cls.other, name="صنف الشركة التانية", sku="OTHER-1", sale_price=Decimal("10")
        )
        cls.other_account = TreasuryAccount.objects.create(
            company=cls.other,
            name="خزينة الشركة التانية",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.other, "1000"),
            current_balance=Decimal("0"),
            branch=cls.other_branch,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _names(self, url):
        resp = self.client.get(url, {"company": self.other.pk})
        self.assertIn(resp.status_code, (200, 403, 400), resp.content)
        if resp.status_code != 200:
            return []
        data = resp.data
        rows = data.get("results", data) if isinstance(data, dict) else data
        return [row for row in rows]

    def test_products_list_is_company_scoped(self):
        rows = self._names("/api/retail/products/")
        self.assertNotIn(self.other_product.pk, [row.get("id") for row in rows])

    def test_branches_list_is_company_scoped(self):
        rows = self._names("/api/core/branches/")
        self.assertNotIn(self.other_branch.pk, [row.get("id") for row in rows])

    def test_customers_list_is_company_scoped(self):
        rows = self._names("/api/partners/customers/")
        self.assertNotIn(self.other_customer.pk, [row.get("id") for row in rows])

    def test_treasury_accounts_list_is_company_scoped(self):
        rows = self._names("/api/treasury/accounts/")
        self.assertNotIn(self.other_account.pk, [row.get("id") for row in rows])

    def test_module_status_is_company_scoped(self):
        resp = self.client.get("/api/modules/available/", {"company": self.other.pk})
        self.assertIn(resp.status_code, (200, 403), resp.content)
        if resp.status_code == 200:
            body = str(resp.data)
            self.assertNotIn(self.other.name, body)

    def test_product_detail_of_another_company_is_404(self):
        """الفلترة شغالة على retrieve مش على list بس."""
        resp = self.client.get(f"/api/retail/products/{self.other_product.pk}/")
        self.assertEqual(resp.status_code, 404, resp.content)
