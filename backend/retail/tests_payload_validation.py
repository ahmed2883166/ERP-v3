"""التجزئة (الدفعة الأولى): أسباب إجراءات الفاتورة وترحيلها وتحويل الأمر.

كانت الـViews تقرأ `request.data` مباشرة: سبب الإلغاء/الرد/العكس يمرّ كما
وصل (ولو لم يكن نصًا)، وتجاوز حد الائتمان يُقرأ بمقارنة نصية، وتاريخ تحويل
أمر البيع يُمرَّر نصًا إلى الخدمة.
"""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, Stock
from treasury.models import TreasuryAccount


class RetailPayloadTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة تجزئة")
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        activate_activity(cls.company, "retail")
        roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.user = User.objects.create_user(
            username="retail_admin", password="x", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.user, roles["admin"], cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="S1",
            purchase_price=50,
            sale_price=100,
            tax_rate=0,
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=10)
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _invoice(self):
        return self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "2", "price": "100"}],
            },
            format="json",
        )

    def test_reason_rejects_unknown_field(self):
        invoice_id = self._invoice().data["id"]
        resp = self.client.post(
            f"/api/retail/invoices/{invoice_id}/cancel/", {"reason": "خطأ", "bogus": 1}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)

    def test_reason_must_be_text(self):
        invoice_id = self._invoice().data["id"]
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/cancel/", {"reason": {"a": 1}}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("reason", resp.data)

    def test_post_rejects_non_boolean_allow_over_limit(self):
        invoice_id = self._invoice().data["id"]
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {"allow_over_limit": "ربما"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("allow_over_limit", resp.data)

    def test_post_accepts_true_string_for_over_limit(self):
        invoice_id = self._invoice().data["id"]
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {"allow_over_limit": "true"}, format="json")
        self.assertIn(resp.status_code, (200, 400), resp.content)
        self.assertNotIn("allow_over_limit", getattr(resp, "data", {}) or {})

    def test_reverse_requires_reason_text(self):
        invoice_id = self._invoice().data["id"]
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/reverse/", {"reason": ""}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("detail", resp.data)

    def test_reverse_rejects_unknown_field(self):
        invoice_id = self._invoice().data["id"]
        resp = self.client.post(
            f"/api/retail/invoices/{invoice_id}/reverse/", {"reason": "تصحيح", "bogus": 1}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)

    def test_convert_order_rejects_bad_invoice_date(self):
        order = self.client.post(
            "/api/retail/orders/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "order_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "100"}],
            },
            format="json",
        )
        self.assertEqual(order.status_code, 201, order.content)
        resp = self.client.post(
            f"/api/retail/orders/{order.data['id']}/convert_to_invoice/",
            {"invoice_date": "ليس-تاريخًا"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("invoice_date", resp.data)


class PosPayloadTests(TestCase):
    """نقطة البيع وإغلاق الوردية بمسلسل."""

    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة نقطة بيع")
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        activate_activity(cls.company, "retail")
        roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.user = User.objects.create_user(
            username="pos_admin", password="x", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.user, roles["admin"], cls.company, cls.branch)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="درج",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        cls.product = Product.objects.create(
            company=cls.company, name="صنف نقاط", sku="P1", purchase_price=10, sale_price=20, tax_rate=0
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=5)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _items(self, **overrides):
        row = {"product": self.product.pk, "quantity": "1"}
        row.update(overrides)
        return [row]

    def test_preview_rejects_non_numeric_quantity(self):
        resp = self.client.post("/api/retail/pos-preview/", {"items": self._items(quantity="كثير")}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("items", resp.data)

    def test_preview_rejects_unknown_field(self):
        resp = self.client.post("/api/retail/pos-preview/", {"items": self._items(), "bogus": 1}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)

    def test_sale_rejects_empty_items(self):
        resp = self.client.post("/api/retail/pos-sale/", {"branch": self.branch.pk, "items": []}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("items", resp.data)

    def test_sale_rejects_non_positive_quantity(self):
        resp = self.client.post(
            "/api/retail/pos-sale/",
            {"branch": self.branch.pk, "items": self._items(quantity="0")},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("items", resp.data)

    def test_session_close_rejects_missing_counted_cash(self):
        session = self.client.post(
            "/api/retail/pos-sessions/",
            {"branch": self.branch.pk, "treasury_account": self.cash.pk},
            format="json",
        )
        self.assertEqual(session.status_code, 201, session.content)
        resp = self.client.post(f"/api/retail/pos-sessions/{session.data['id']}/close/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("counted_cash", resp.data)
