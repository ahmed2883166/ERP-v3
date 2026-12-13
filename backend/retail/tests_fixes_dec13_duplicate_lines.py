"""بند 19: نفس الصنف في أكثر من بند بفاتورة بيع كان يرجّع خطأ خادم 500.

القيد الفريد (فاتورة، منتج) يمنع بندين لنفس الصنف، فإدخال الصنف مرتين
كان ينفجر IntegrityError. المطلوب: البنود المتطابقة تُجمع، والمختلفة
تُرفض برسالة واضحة (400) بدل 500.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name="شركة التكرار")
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class DuplicateProductLinesTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف مكرر",
            sku="DUP-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="dup-recv",
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("10000"),
        )

    def _body(self, lines, payment_method="CREDIT"):
        return {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "invoice_date": "2026-12-01",
            "payment_method": payment_method,
            "lines": lines,
        }

    def test_same_product_twice_is_merged_not_500(self):
        resp = self.client.post(
            "/api/retail/invoices/",
            self._body(
                [
                    {"product": self.product.pk, "quantity": "1", "unit_price": "100", "tax_rate": "14"},
                    {"product": self.product.pk, "quantity": "2", "unit_price": "100", "tax_rate": "14"},
                ]
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        lines = list(invoice.lines.all())
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].quantity, Decimal("3.000"))
        # 3 × 100 + 14% = 342
        self.assertEqual(invoice.total, Decimal("342.00"))
        self.assertEqual(invoice.tax_total, Decimal("42.00"))

    def test_same_product_different_price_is_clear_400(self):
        resp = self.client.post(
            "/api/retail/invoices/",
            self._body(
                [
                    {"product": self.product.pk, "quantity": "1", "unit_price": "100", "tax_rate": "14"},
                    {"product": self.product.pk, "quantity": "1", "unit_price": "120", "tax_rate": "14"},
                ]
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مكرر", str(resp.content, "utf-8"))
        self.assertEqual(SalesInvoice.objects.filter(company=self.company).count(), 0)

    def test_different_products_still_two_lines(self):
        other = Product.objects.create(
            company=self.company,
            name="صنف آخر",
            sku="DUP-2",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
        )
        resp = self.client.post(
            "/api/retail/invoices/",
            self._body(
                [
                    {"product": self.product.pk, "quantity": "1", "unit_price": "100", "tax_rate": "14"},
                    {"product": other.pk, "quantity": "1", "unit_price": "20", "tax_rate": "14"},
                ]
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.lines.count(), 2)

    def test_edit_with_duplicate_lines_also_merged(self):
        resp = self.client.post(
            "/api/retail/invoices/",
            self._body([{"product": self.product.pk, "quantity": "1", "unit_price": "100", "tax_rate": "14"}]),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.patch(
            f"/api/retail/invoices/{invoice_id}/",
            self._body(
                [
                    {"product": self.product.pk, "quantity": "1", "unit_price": "100", "tax_rate": "14"},
                    {"product": self.product.pk, "quantity": "1", "unit_price": "100", "tax_rate": "14"},
                ]
            ),
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        self.assertEqual(invoice.lines.count(), 1)
        self.assertEqual(invoice.lines.first().quantity, Decimal("2.000"))

    def test_pos_same_product_twice(self):
        session = self.client.post(
            "/api/retail/pos-sessions/",
            {"branch": self.branch.pk, "treasury_account": self.cash.pk, "opening_balance": "100"},
            format="json",
        )
        self.assertEqual(session.status_code, 201, session.content)
        resp = self.client.post(
            "/api/retail/pos-sale/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "payment_method": "CASH",
                "items": [
                    {"product": self.product.pk, "quantity": "1"},
                    {"product": self.product.pk, "quantity": "2"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.lines.count(), 1)
        self.assertEqual(invoice.lines.first().quantity, Decimal("3.000"))
