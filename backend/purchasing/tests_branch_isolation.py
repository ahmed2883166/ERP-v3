"""عزل الفروع في عروض أسعار الموردين: العرض يتبع فرع طلبه، وربطه بطلب
فرع آخر أو ببنود طلب آخر مرفوض على مسار الكتابة لا على القائمة وحدها."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Branch, User
from partners.models import Supplier
from permissions.services import assign_role, seed_default_roles
from purchasing.models import SupplierQuote, SupplierQuoteLine, SupplierRFQ, SupplierRFQLine
from purchasing.tests import make_company
from retail.models import Product


def rows(resp):
    return resp.data["results"] if isinstance(resp.data, dict) and "results" in resp.data else resp.data


class SupplierQuoteBranchIsolationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.roles = seed_default_roles(self.company)
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        # مستخدم محدود بفرع (محاسب فرع ثانٍ) — بلا صلاحية «كل الفروع».
        self.user = User.objects.create_user(
            username="acc-quotes", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch2
        )
        assign_role(self.user, self.roles["accountant"], self.company, self.branch2)
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف عزل",
            sku="BQ1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate="0",
        )
        self.supplier_main = Supplier.objects.create(company=self.company, name="مورّد الفرع الرئيسي")
        self.supplier_second = Supplier.objects.create(company=self.company, name="مورّد الفرع الثاني")
        self.rfq_main, self.line_main = self._rfq(self.branch, "RFQ-M")
        self.rfq_second, self.line_second = self._rfq(self.branch2, "RFQ-B2")
        # عرض مورّد في الفرع الرئيسي (بيانات قائمة للاختبار).
        self.quote_main = SupplierQuote.objects.create(rfq=self.rfq_main, supplier=self.supplier_main, delivery_days=2)
        SupplierQuoteLine.objects.create(quote=self.quote_main, rfq_line=self.line_main, unit_price=Decimal("40"))
        self.quote_second = SupplierQuote.objects.create(
            rfq=self.rfq_second, supplier=self.supplier_second, delivery_days=2
        )
        SupplierQuoteLine.objects.create(quote=self.quote_second, rfq_line=self.line_second, unit_price=Decimal("45"))

    def _rfq(self, branch, number):
        rfq = SupplierRFQ.objects.create(
            company=self.company,
            branch=branch,
            number=number,
            title=f"طلب {number}",
            rfq_date=datetime.date(2026, 12, 1),
            status=SupplierRFQ.Status.SENT,
        )
        line = SupplierRFQLine.objects.create(rfq=rfq, product=self.product, quantity=Decimal("10"))
        return rfq, line

    def _as_branch_user(self):
        self.client.force_authenticate(user=self.user)

    def test_quote_list_is_branch_scoped(self):
        self._as_branch_user()
        resp = self.client.get("/api/purchasing/quotes/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({row["id"] for row in rows(resp)}, {self.quote_second.pk})
        # صاحب «كل الفروع» يرى عروض الفروع كلها كما كان.
        self.client.force_authenticate(user=self.admin)
        resp = self.client.get("/api/purchasing/quotes/", format="json")
        self.assertEqual({row["id"] for row in rows(resp)}, {self.quote_main.pk, self.quote_second.pk})

    def test_create_quote_on_other_branch_rfq_is_refused(self):
        self._as_branch_user()
        # مورّد بلا عرض سابق على الطلب — لا يمنع الإنشاء إلا حارس الفرع.
        fresh = Supplier.objects.create(company=self.company, name="مورّد خامس")
        resp = self.client.post(
            "/api/purchasing/quotes/",
            {
                "rfq": self.rfq_main.pk,
                "supplier": fresh.pk,
                "delivery_days": 3,
                "lines": [{"rfq_line": self.line_main.pk, "unit_price": "30"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        # عرض الفرع الرئيسي واحد كما كان — لم يُضف عرض جديد.
        self.assertEqual(SupplierQuote.objects.filter(rfq=self.rfq_main).count(), 1)

    def test_update_quote_to_other_branch_rfq_is_refused(self):
        self._as_branch_user()
        resp = self.client.patch(
            f"/api/purchasing/quotes/{self.quote_second.pk}/", {"rfq": self.rfq_main.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.quote_second.refresh_from_db()
        self.assertEqual(self.quote_second.rfq_id, self.rfq_second.pk)

    def test_quote_line_from_another_rfq_is_refused(self):
        self._as_branch_user()
        resp = self.client.patch(
            f"/api/purchasing/quotes/{self.quote_second.pk}/",
            {"lines": [{"rfq_line": self.line_main.pk, "unit_price": "30"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(self.quote_second.lines.filter(rfq_line=self.line_second).exists())

    def test_branch_user_creates_quote_on_own_rfq(self):
        self._as_branch_user()
        extra = Supplier.objects.create(company=self.company, name="مورّد ثالث")
        resp = self.client.post(
            "/api/purchasing/quotes/",
            {
                "rfq": self.rfq_second.pk,
                "supplier": extra.pk,
                "delivery_days": 1,
                "lines": [{"rfq_line": self.line_second.pk, "unit_price": "35"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(SupplierQuote.objects.get(pk=resp.data["id"]).rfq_id, self.rfq_second.pk)

    def test_company_level_user_keeps_working_across_branches(self):
        """صاحب branch:all يراجع ويعدّل عروض أي فرع كما كان."""
        resp = self.client.patch(
            f"/api/purchasing/quotes/{self.quote_second.pk}/",
            {"delivery_days": 5},
            HTTP_X_BRANCH="all",
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.quote_second.refresh_from_db()
        self.assertEqual(self.quote_second.delivery_days, 5)
        resp = self.client.post(
            "/api/purchasing/quotes/",
            {
                "rfq": self.rfq_main.pk,
                "supplier": Supplier.objects.create(company=self.company, name="مورّد رابع").pk,
                "delivery_days": 4,
                "lines": [{"rfq_line": self.line_main.pk, "unit_price": "28"}],
            },
            HTTP_X_BRANCH="all",
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
