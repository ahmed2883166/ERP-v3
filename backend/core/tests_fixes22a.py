"""fixes22 A: عزل الفروع في 25 واجهة + تحويل الخزينة (fill_branch)."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from core.models import Branch, User
from core.tests_branch_scoping import make_company
from hr.models import Department
from partners.services import create_customer_with_opening, create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from purchasing.models import PurchaseOrder
from retail.models import SalesOrder
from treasury.models import TreasuryAccount


class BranchIsolationFixes22aTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.today = datetime.date.today()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.po_own = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PO-OWN",
            order_date=self.today,
        )
        self.po_other = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch2,
            supplier=self.supplier,
            number="PO-OTHER",
            order_date=self.today,
        )
        SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SO-OWN",
            order_date=self.today,
        )
        SalesOrder.objects.create(
            company=self.company,
            branch=self.branch2,
            customer=self.customer,
            number="SO-OTHER",
            order_date=self.today,
        )
        Department.objects.create(company=self.company, branch=self.branch, code="D1", name_ar="إدارة أ")
        Department.objects.create(company=self.company, branch=self.branch2, code="D2", name_ar="إدارة ب")
        self.cash = self._cash(self.branch, "صندوق الرئيسي")
        self.cash2 = self._cash(self.branch2, "صندوق الثاني")
        roles = seed_default_roles(self.company)
        self.limited = User.objects.create_user(
            username="branch_acc22",
            password="pass12345",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.limited, roles["accountant"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.limited)

    def _cash(self, branch, name):
        return TreasuryAccount.objects.create(
            company=self.company,
            branch=branch,
            name=name,
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("20000"),
            opening_balance=Decimal("20000"),
        )

    def test_purchase_orders_scoped_and_retrieve_other_404(self):
        resp = self.client.get("/api/purchasing/orders/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({r["id"] for r in resp.data["results"]}, {self.po_own.pk})
        resp = self.client.get(f"/api/purchasing/orders/{self.po_other.pk}/", format="json")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_sales_orders_and_departments_scoped(self):
        resp = self.client.get("/api/retail/orders/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({r["branch"] for r in resp.data["results"]}, {self.branch.pk})
        resp = self.client.get("/api/hr/departments/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        self.assertEqual({r["code"] for r in rows}, {"D1"})

    def test_fill_branch_create_other_denied_omitted_filled(self):
        body = {"supplier": self.supplier.pk, "order_date": str(self.today), "lines": []}
        resp = self.client.post("/api/purchasing/orders/", {**body, "branch": self.branch2.pk}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        resp = self.client.post("/api/purchasing/orders/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["branch"], self.branch.pk)

    def test_treasury_transfer_other_branch_account_refused(self):
        resp = self.client.post(
            "/api/treasury/transfers/",
            {
                "from_account": self.cash2.pk,
                "to_account": self.cash.pk,
                "amount": "100",
                "transfer_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فرع آخر", resp.content.decode())
