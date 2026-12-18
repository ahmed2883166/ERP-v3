"""حد الخصم يُفحص على المجموع: خصومات البنود + خصم المستند، لا كل واحد وحده.

بند بخصم 1,000 ومستند بخصم 1,000 على 10,000 = خصم فعلي 20% وكان يمرّ بلا
اعتماد لأن كل خصم يُفحص وحده. وتقليص البنود بعد ضبط الخصم (10,000 بخصم
1,000 ثم بنود بـ1,100) كان يرفع النسبة إلى 91% بلا إعادة فحص.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, SalesInvoice, Stock
from retail.tests import make_company


class CombinedDiscountLimitTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        roles = seed_default_roles(cls.company)
        cls.sales_user = User.objects.create_user(
            username="sales-combined", password="pass1234", role=User.Role.SALES, company=cls.company, branch=cls.branch
        )
        assign_role(cls.sales_user, roles["sales"], cls.company, cls.branch)
        # مبيعات + محاسب (يملك retail:approve) لاختبار أن المعتمِد يمرّ.
        cls.sales_approver = User.objects.create_user(
            username="sales-combined-approver",
            password="pass1234",
            role=User.Role.SALES,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.sales_approver, roles["sales"], cls.company, cls.branch)
        assign_role(cls.sales_approver, roles["accountant"], cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل خصم", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف خصم",
            sku="COMB-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("100"))
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.sales_user.refresh_from_db()
        self.sales_approver.refresh_from_db()

    def _body(self, *, line_discount="0", document_discount=None, quantity="10"):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [
                {
                    "product": self.product.pk,
                    "quantity": quantity,
                    "price": "100",
                    "discount_amount": line_discount,
                }
            ],
        }
        if document_discount is not None:
            body["discount_total"] = document_discount
        return body

    def test_line_plus_document_discount_over_limit_is_refused(self):
        # 100 بند + 100 مستند على 1,000 = 20% بحد 10%.
        self.client.force_authenticate(user=self.sales_user)
        resp = self.client.post(
            "/api/retail/invoices/", self._body(line_discount="100", document_discount="100"), format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("retail:approve", str(resp.content, "utf-8"))

    def test_line_plus_document_discount_within_limit_is_accepted(self):
        # 50 + 50 = 100 = 10% بالضبط: مسموح.
        self.client.force_authenticate(user=self.sales_user)
        resp = self.client.post(
            "/api/retail/invoices/", self._body(line_discount="50", document_discount="50"), format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_approver_may_exceed_combined_limit(self):
        self.client.force_authenticate(user=self.sales_approver)
        resp = self.client.post(
            "/api/retail/invoices/", self._body(line_discount="100", document_discount="100"), format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_shrinking_lines_rechecks_stored_document_discount(self):
        self.client.force_authenticate(user=self.sales_user)
        resp = self.client.post("/api/retail/invoices/", self._body(document_discount="100"), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.json()["id"]
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        self.assertEqual(invoice.discount_total_fc, Decimal("100"))
        # بنود بـ100 فقط بخصم محفوظ 100 = خصم 100%: يجب أن يُرفض بلا اعتماد.
        resp = self.client.patch(
            f"/api/retail/invoices/{invoice_id}/",
            {
                "lines": [
                    {"product": self.product.pk, "quantity": "1", "price": "100", "discount_amount": "0"},
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("retail:approve", str(resp.content, "utf-8"))

    def test_shrinking_lines_within_limit_is_accepted(self):
        self.client.force_authenticate(user=self.sales_user)
        resp = self.client.post("/api/retail/invoices/", self._body(document_discount="50"), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.json()["id"]
        # بنود بـ600 وخصم محفوظ 50 = 8.3%: مسموح.
        resp = self.client.patch(
            f"/api/retail/invoices/{invoice_id}/",
            {
                "lines": [
                    {"product": self.product.pk, "quantity": "6", "price": "100", "discount_amount": "0"},
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
