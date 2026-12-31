"""اختبارات نطاق الفروع — الترويسة X-Branch، فرع المستخدم،
«كل الفروع» للمدير، فرع حساب الخزينة، وتثبيت الفرع الافتراضي."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, Stock
from treasury.models import TreasuryAccount


def make_company(*, assign_admin_to_branch: bool = True):
    """شركة جاهزة للاختبار + مديرها.

    **تحذير:** ``assign_admin_to_branch=True`` (الافتراضي، للتوافق مع
    الاختبارات القائمة) يسند دور ``admin`` — الحامل لـ``core:branch_all`` —
    على فرع **بلا actor**، أي متجاوزًا ``assert_role_not_branch_scoped_branch_all``.
    ده يبني حالة **غير مشروعة في الإنتاج**: ``create_company_with_setup``
    بيسند الدور نفسه بلا فرع (core/services.py)، فالحالة لا تُخلق هناك.
    أي اختبار جديد بيقيس سلوك إسناد الأدوار أو صلاحية كل الفروع لازم
    يمرّر ``assign_admin_to_branch=False``؛ والـTrue هنا للحفاظ على شكل
    البيانات اللي التستات القديمة بتبني عليه فقط.
    """
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin",
        password="<redacted>",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch if assign_admin_to_branch else None)
    return company, branch, user


class BranchScopingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("10"))
        Stock.objects.create(company=cls.company, branch=cls.branch2, product=cls.product, quantity=Decimal("5"))

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.branch2.refresh_from_db()

    def _invoice(self, branch):
        body = {
            "branch": branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": str(datetime.date.today()),
            "lines": [{"product": self.product.pk, "quantity": "1", "price": "100"}],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_default_scope_is_user_branch(self):
        self._invoice(self.branch)
        self._invoice(self.branch2)
        resp = self.client.get("/api/retail/invoices/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        branches = {row["branch"] for row in resp.data["results"]}
        self.assertEqual(branches, {self.branch.pk})

    def test_header_switches_branch(self):
        self._invoice(self.branch)
        self._invoice(self.branch2)
        resp = self.client.get("/api/retail/invoices/", HTTP_X_BRANCH=str(self.branch2.pk), format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        branches = {row["branch"] for row in resp.data["results"]}
        self.assertEqual(branches, {self.branch2.pk})

    def test_header_all_shows_every_branch(self):
        self._invoice(self.branch)
        self._invoice(self.branch2)
        resp = self.client.get("/api/retail/invoices/", HTTP_X_BRANCH="all", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        branches = {row["branch"] for row in resp.data["results"]}
        self.assertEqual(branches, {self.branch.pk, self.branch2.pk})

    def test_stock_scoped_by_header(self):
        resp = self.client.get("/api/retail/stock/", HTTP_X_BRANCH=str(self.branch2.pk), format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({row["branch"] for row in resp.data["results"]}, {self.branch2.pk})

    def test_treasury_account_defaults_to_active_branch(self):
        resp = self.client.post(
            "/api/treasury/accounts/",
            {
                "name": "صندوق الفرع الثاني",
                "kind": "CASH",
                "account": get_account(self.company, "1000").pk,
                "opening_balance": "0",
            },
            HTTP_X_BRANCH=str(self.branch2.pk),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["branch"], self.branch2.pk)
        account = TreasuryAccount.objects.get(pk=resp.data["id"])
        self.assertEqual(account.branch_id, self.branch2.pk)

    def test_treasury_account_without_any_branch_refused(self):
        self.user.branch = None
        self.user.save(update_fields=["branch"])
        resp = self.client.post(
            "/api/treasury/accounts/",
            {
                "name": "صندوق بلا فرع",
                "kind": "CASH",
                "account": get_account(self.company, "1000").pk,
                "opening_balance": "0",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_set_branch_persists_user_default(self):
        resp = self.client.post("/api/core/users/set-branch/", {"branch": self.branch2.pk}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.user.refresh_from_db()
        self.assertEqual(self.user.branch_id, self.branch2.pk)
        # والقوائم تتبع الفرع الجديد افتراضيًا.
        self._invoice(self.branch)
        self._invoice(self.branch2)
        resp = self.client.get("/api/retail/invoices/", format="json")
        branches = {row["branch"] for row in resp.data["results"]}
        self.assertEqual(branches, {self.branch2.pk})

    def test_set_branch_rejects_other_company_branch(self):
        other = create_company_with_setup(name="شركة أخرى", currency_code="EGP", country="EG")
        foreign = Branch.objects.create(company=other, name="فرع غريب")
        resp = self.client.post("/api/core/users/set-branch/", {"branch": foreign.pk}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_reset_password_by_admin(self):
        target = User.objects.create_user(
            username="emp1", password="<redacted>", role=User.Role.SALES, company=self.company, branch=self.branch
        )
        resp = self.client.post(
            f"/api/core/users/{target.pk}/reset-password/",
            {"password": "newpass123"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        target.refresh_from_db()
        self.assertTrue(target.check_password("newpass123"))
