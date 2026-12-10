"""سعر بند فاتورة البيع من الخادم: تعديله يحتاج retail:approve.

قرار 2026-12-10: من يملك صلاحية الاعتماد يعدّل السعر، وغيره لا يعدّله
حتى لو أرسل الطلب مباشرة إلى الـAPI (لا اعتماد على الشاشة). الخصم يبقى
على حقوله (discount_amount وخصم الفاتورة) لا على تعديل السعر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, SalesInvoice, Stock
from retail.tests import make_approver, make_company


class InvoiceLinePricePermissionTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.approver = make_approver(self.company, self.branch)
        roles = seed_default_roles(self.company)
        self.sales_user = User.objects.create_user(
            username="sales1",
            password="pass1234",
            role=User.Role.SALES,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.sales_user, roles["sales"], self.company, self.branch)
        # دور مبيعات (ينشئ الفواتير) + دور محاسب (يملك retail:approve).
        self.sales_approver = User.objects.create_user(
            username="sales_approver",
            password="pass1234",
            role=User.Role.SALES,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.sales_approver, roles["sales"], self.company, self.branch)
        assign_role(self.sales_approver, roles["accountant"], self.company, self.branch)
        self.client = APIClient()
        self.customer = create_customer_with_opening(company=self.company, name="عميل اختبار", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("50"))
        self.today = str(datetime.date.today())

    def _body(self, price, discount="0"):
        return {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [
                {
                    "product": self.product.pk,
                    "quantity": "2",
                    "price": price,
                    "discount_amount": discount,
                }
            ],
        }

    def test_price_change_refused_without_approve_permission(self):
        self.client.force_authenticate(user=self.sales_user)
        resp = self.client.post("/api/retail/invoices/", self._body("80"), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("retail:approve", str(resp.content, "utf-8"))
        self.assertFalse(SalesInvoice.objects.exists())

    def test_catalog_price_accepted_without_approve_permission(self):
        self.client.force_authenticate(user=self.sales_user)
        resp = self.client.post("/api/retail/invoices/", self._body("100"), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(str(resp.data["lines"][0]["unit_price"])), Decimal("100"))

    def test_price_change_allowed_with_approve_permission(self):
        self.client.force_authenticate(user=self.sales_approver)
        resp = self.client.post("/api/retail/invoices/", self._body("80"), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(str(resp.data["lines"][0]["unit_price"])), Decimal("80"))

    def test_discount_still_allowed_without_approve_permission(self):
        # الخصم ليس تعديل سعر: بند بسعر القائمة مع خصم يمر بلا retail:approve.
        self.client.force_authenticate(user=self.sales_user)
        resp = self.client.post("/api/retail/invoices/", self._body("100", discount="20"), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(str(resp.data["lines"][0]["discount_amount"])), Decimal("20"))

    def test_price_change_on_update_refused_without_approve_permission(self):
        self.client.force_authenticate(user=self.sales_approver)
        created = self.client.post("/api/retail/invoices/", self._body("100"), format="json")
        self.assertEqual(created.status_code, 201, created.content)
        invoice_id = created.data["id"]
        self.client.force_authenticate(user=self.sales_user)
        resp = self.client.patch(
            f"/api/retail/invoices/{invoice_id}/", {"lines": self._body("80")["lines"]}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("retail:approve", str(resp.content, "utf-8"))
        self.assertEqual(Decimal(str(SalesInvoice.objects.get(pk=invoice_id).lines.get().unit_price)), Decimal("100"))
