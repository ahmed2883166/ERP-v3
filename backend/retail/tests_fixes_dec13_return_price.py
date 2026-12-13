"""بند 4: مرتجع بيع بسعر أعلى من سعر البيع أو لعميل مختلف عن الأصلي.

المرتجع يعكس بيعًا بعينه: ردّ أكثر مما حُصّل يخصم من ذمة العميل ما لم
يُحصّل أصلًا (يبقى 1100 دائنًا بلا تفسير)، وردّ لعميل آخر يخصم ذمة من
لم يبع له. كلاهما مرفوض قبل أي مخزون أو قيد أو خزينة.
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
from retail.models import Product, SalesInvoice, SalesReturn
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name="شركة المرتجعات")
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


class SalesReturnPriceAndCustomerTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # معتمد ثانٍ: اعتماد الفاتورة لا يكون من مُنشئها.
        from permissions.services import seed_default_roles as _roles

        roles = _roles(self.company)
        self.approver = User.objects.create_user(
            username="approver",
            password="pass1234",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.approver, roles["admin"], self.company, self.branch)
        self.customer = create_customer_with_opening(company=self.company, name="عميل أصلي", opening_balance=0)
        self.other_customer = create_customer_with_opening(company=self.company, name="عميل آخر", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="RET-1",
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
            source_id="ret-recv",
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("10000"),
        )

    def _posted_invoice(self):
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": "2026-12-01",
                "payment_method": "CREDIT",
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_price": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.user)
        return SalesInvoice.objects.get(pk=invoice_id)

    def _return_body(self, invoice, *, customer=None, unit_price="100", quantity="1"):
        return {
            "branch": self.branch.pk,
            "sales_invoice": invoice.pk,
            "customer": (customer or self.customer).pk,
            "return_date": "2026-12-02",
            "lines": [
                {
                    "product": self.product.pk,
                    "invoice_line": invoice.lines.first().pk,
                    "quantity": quantity,
                    "unit_price": unit_price,
                    "tax_rate": "0",
                }
            ],
        }

    def test_return_above_sale_price_is_rejected(self):
        invoice = self._posted_invoice()
        resp = self.client.post("/api/retail/returns/", self._return_body(invoice, unit_price="150"), format="json")
        if resp.status_code == 201:
            resp = self.client.post(f"/api/retail/returns/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("أعلى من سعر البيع", str(resp.content, "utf-8"))
        self.assertEqual(SalesReturn.objects.filter(status=SalesReturn.Status.POSTED).count(), 0)

    def test_return_for_another_customer_is_rejected(self):
        invoice = self._posted_invoice()
        resp = self.client.post(
            "/api/retail/returns/", self._return_body(invoice, customer=self.other_customer), format="json"
        )
        if resp.status_code == 201:
            resp = self.client.post(f"/api/retail/returns/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("لا يطابق عميل الفاتورة", str(resp.content, "utf-8"))
        self.assertEqual(SalesReturn.objects.filter(status=SalesReturn.Status.POSTED).count(), 0)

    def test_normal_return_at_sale_price_still_posts(self):
        invoice = self._posted_invoice()
        resp = self.client.post("/api/retail/returns/", self._return_body(invoice), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/retail/returns/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(SalesReturn.objects.filter(status=SalesReturn.Status.POSTED).count(), 1)
