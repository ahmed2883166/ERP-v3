"""عزل الفروع: مستخدم غير مدير بلا فرع (branch=None) لا يقرأ
بيانات كل الفروع — يُرفض 403 بدل أن تعني None «كل الفروع»."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.exceptions import PermissionDenied
from rest_framework.request import Request
from rest_framework.test import APIClient, APIRequestFactory

from core.models import Branch, User
from core.permissions import branch_from_request
from core.tests_branch_scoping import make_company
from partners.services import create_customer_with_opening
from permissions.models import Role
from permissions.services import assign_role
from retail.models import Product, Stock


class BranchNoneIsolationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("10"))
        Stock.objects.create(company=self.company, branch=self.branch2, product=self.product, quantity=Decimal("5"))
        # فواتير في الفرعين ينشئها المدير.
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin)
        self.invoice_ids = []
        for branch in (self.branch, self.branch2):
            resp = admin_client.post(
                "/api/retail/invoices/",
                {
                    "branch": branch.pk,
                    "customer": self.customer.pk,
                    "payment_method": "CREDIT",
                    "invoice_date": str(datetime.date.today()),
                    "lines": [{"product": self.product.pk, "quantity": "1", "price": "100"}],
                },
                format="json",
            )
            self.assertEqual(resp.status_code, 201, resp.content)
            self.invoice_ids.append(resp.data["id"])
        # موظف مبيعات عادي حسابه غير مرتبط بأي فرع.
        self.sales = User.objects.create_user(
            username="sales-nobranch",
            password="pass12345",
            role=User.Role.SALES,
            company=self.company,
            branch=None,
        )
        sales_role = Role.objects.get(company=self.company, code="sales")
        assign_role(self.sales, sales_role, self.company, None)
        self.client = APIClient()
        self.client.force_authenticate(user=self.sales)

    def test_no_branch_sales_invoices_denied(self):
        resp = self.client.get("/api/retail/invoices/", format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_no_branch_stock_denied(self):
        resp = self.client.get("/api/retail/stock/", format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_no_branch_all_header_denied_not_main_branch(self):
        for url in ("/api/retail/invoices/", "/api/retail/stock/"):
            resp = self.client.get(url, HTTP_X_BRANCH="all", format="json")
            self.assertEqual(resp.status_code, 403, (url, resp.content))

    def test_no_branch_specific_branch_denied(self):
        resp = self.client.get("/api/retail/stock/", HTTP_X_BRANCH=str(self.branch.pk), format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_no_branch_invoice_detail_denied(self):
        resp = self.client.get(f"/api/retail/invoices/{self.invoice_ids[0]}/", format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_no_branch_explicit_only_report_scope_denied(self):
        request = Request(APIRequestFactory().get("/api/reports/"))
        request.user = self.sales
        with self.assertRaises(PermissionDenied):
            branch_from_request(request, explicit_only=True)

    def test_manager_without_branch_still_sees_all(self):
        self.admin.branch = None
        self.admin.save(update_fields=["branch"])
        client = APIClient()
        client.force_authenticate(user=self.admin)
        resp = client.get("/api/retail/stock/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({r["branch"] for r in resp.data["results"]}, {self.branch.pk, self.branch2.pk})
