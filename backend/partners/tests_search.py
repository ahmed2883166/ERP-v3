"""اختبارات بحث قوائم الشركاء (?search= على الاسم/الهاتف/الرقم الضريبي)."""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from partners.services import (
    create_customer_with_opening,
    create_supplier_with_opening,
)
from permissions.services import assign_role, seed_default_roles


def make_company():
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin",
        password="x",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class PartnersSearchTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.qs = f"?company={self.company.pk}"
        self.cust_a = create_customer_with_opening(
            company=self.company, name="أحمد محمد", phone="01011111111", tax_number="TAX-100", opening_balance=0
        )
        self.cust_b = create_customer_with_opening(
            company=self.company, name="سارة علي", phone="01022222222", tax_number="TAX-200", opening_balance=0
        )
        self.sup_a = create_supplier_with_opening(
            company=self.company,
            name="شركة تجريبية للعرض",
            phone="01133333333",
            tax_number="TAX-300",
            opening_balance=0,
        )
        self.sup_b = create_supplier_with_opening(
            company=self.company, name="مؤسسة الفجر", phone="01144444444", tax_number="TAX-400", opening_balance=0
        )

    def _list(self, path):
        resp = self.client.get(path)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data["results"] if isinstance(resp.data, dict) else resp.data

    def _names(self, rows):
        return {r["name"] for r in rows}

    # -- العملاء --------------------------------------------------------------
    def test_customer_search_by_name(self):
        rows = self._list(f"/api/partners/customers/{self.qs}&search=أحمد")
        self.assertEqual(self._names(rows), {"أحمد محمد"})

    def test_customer_search_by_phone(self):
        rows = self._list(f"/api/partners/customers/{self.qs}&search=01022222222")
        self.assertEqual(self._names(rows), {"سارة علي"})

    def test_customer_search_by_tax_number(self):
        rows = self._list(f"/api/partners/customers/{self.qs}&search=TAX-100")
        self.assertEqual(self._names(rows), {"أحمد محمد"})

    def test_customer_search_empty(self):
        rows = self._list(f"/api/partners/customers/{self.qs}&search=ZZZNOTFOUND")
        self.assertEqual(rows, [])

    # -- الموردون --------------------------------------------------------------
    def test_supplier_search_by_name(self):
        rows = self._list(f"/api/partners/suppliers/{self.qs}&search=الفجر")
        self.assertEqual(self._names(rows), {"مؤسسة الفجر"})

    def test_supplier_search_by_phone(self):
        rows = self._list(f"/api/partners/suppliers/{self.qs}&search=01133333333")
        self.assertEqual(self._names(rows), {"شركة تجريبية للعرض"})

    def test_supplier_search_by_tax_number(self):
        rows = self._list(f"/api/partners/suppliers/{self.qs}&search=TAX-400")
        self.assertEqual(self._names(rows), {"مؤسسة الفجر"})

    def test_supplier_search_empty(self):
        rows = self._list(f"/api/partners/suppliers/{self.qs}&search=ZZZNOTFOUND")
        self.assertEqual(rows, [])
