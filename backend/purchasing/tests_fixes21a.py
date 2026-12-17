"""fixes21 A: عزل فرع دفعات الموردين المقدمة (قائمة/فتح/عكس/إنشاء)."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from core.models import Branch, User
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from purchasing.models import SupplierAdvance
from purchasing.services import create_supplier_advance
from purchasing.tests import make_company
from treasury.models import TreasuryAccount


class SupplierAdvanceBranchIsolationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.cash = cls._cash(cls, cls.branch, "صندوق الرئيسي")
        cls.cash2 = cls._cash(cls, cls.branch2, "صندوق الثاني")
        cls.today = datetime.date.today()
        cls.own = cls._advance(cls, cls.branch, cls.cash, "1000")
        cls.other = cls._advance(cls, cls.branch2, cls.cash2, "2000")
        # مستخدم محدود بفرعه (محاسب بلا صلاحية كل الفروع).
        roles = seed_default_roles(cls.company)
        cls.limited = User.objects.create_user(
            username="branch_acc",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.limited, roles["accountant"], cls.company, cls.branch)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.limited)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.branch2.refresh_from_db()
        self.supplier.refresh_from_db()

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

    def _advance(self, branch, cash, amount):
        return create_supplier_advance(
            company=self.company,
            branch=branch,
            supplier=self.supplier,
            treasury_account=cash,
            amount=Decimal(amount),
            advance_date=self.today,
            user=self.admin,
        )

    def test_list_only_own_branch(self):
        resp = self.client.get("/api/purchasing/supplier-advances/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertEqual(ids, {self.own.pk})

    def test_retrieve_other_branch_404(self):
        resp = self.client.get(f"/api/purchasing/supplier-advances/{self.other.pk}/", format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.client.get(f"/api/purchasing/supplier-advances/{self.own.pk}/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_reverse_other_branch_404_and_unchanged(self):
        resp = self.client.post(f"/api/purchasing/supplier-advances/{self.other.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.other.refresh_from_db()
        self.assertEqual(self.other.status, SupplierAdvance.Status.OPEN)

    def test_create_other_branch_denied_own_ok(self):
        body = {
            "supplier": self.supplier.pk,
            "amount": "500",
            "advance_date": str(self.today),
        }
        resp = self.client.post(
            "/api/purchasing/supplier-advances/",
            {**body, "branch": self.branch2.pk, "treasury_account": self.cash2.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(SupplierAdvance.objects.filter(branch=self.branch2, amount=Decimal("500")).exists())
        resp = self.client.post(
            "/api/purchasing/supplier-advances/",
            {**body, "branch": self.branch.pk, "treasury_account": self.cash.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_admin_sees_all_branches(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.get("/api/purchasing/supplier-advances/", HTTP_X_BRANCH="all", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertEqual(ids, {self.own.pk, self.other.pk})
