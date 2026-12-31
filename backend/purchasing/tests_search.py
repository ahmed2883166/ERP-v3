"""اختبارات بحث وفلترة قوائم المشتريات (?search= و ?status= و ?date_from/?date_to=)."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from purchasing.models import (
    PurchaseInvoice,
    PurchaseOrder,
    PurchaseReturn,
    SupplierPayment,
)
from retail.models import Product
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name=unique_company_name())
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
        password="x",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class PurchasingSearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.qs = f"?company={cls.company.pk}"
        cls.sup_a = create_supplier_with_opening(company=cls.company, name="مورّد أول", opening_balance=0)
        cls.sup_b = create_supplier_with_opening(company=cls.company, name="مورّد ثان", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
        )
        d1 = datetime.date(2026, 1, 10)
        d2 = datetime.date(2026, 2, 15)
        d3 = datetime.date(2026, 3, 20)
        cls.po1 = PurchaseOrder.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.sup_a,
            number="PO-001",
            order_date=d1,
            status=PurchaseOrder.Status.DRAFT,
        )
        cls.po2 = PurchaseOrder.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.sup_b,
            number="PO-002",
            order_date=d2,
            status=PurchaseOrder.Status.APPROVED,
        )
        cls.pi1 = PurchaseInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.sup_a,
            number="PI-001",
            invoice_date=d1,
            status=PurchaseInvoice.Status.DRAFT,
        )
        cls.pi2 = PurchaseInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.sup_b,
            number="PI-002",
            invoice_date=d2,
            status=PurchaseInvoice.Status.POSTED,
        )
        cls.pi3 = PurchaseInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.sup_a,
            number="PI-003",
            invoice_date=d3,
            status=PurchaseInvoice.Status.POSTED,
        )
        cls.pr1 = PurchaseReturn.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.sup_a,
            purchase_invoice=cls.pi1,
            number="PR-001",
            return_date=d1,
            status=PurchaseReturn.Status.DRAFT,
        )
        cls.pr2 = PurchaseReturn.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.sup_b,
            purchase_invoice=cls.pi2,
            number="PR-002",
            return_date=d2,
            status=PurchaseReturn.Status.POSTED,
        )
        cls.pay1 = SupplierPayment.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.sup_a,
            treasury_account=cls.cash,
            number="PAY-001",
            payment_date=d1,
            amount=Decimal("500"),
        )
        cls.pay2 = SupplierPayment.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.sup_b,
            treasury_account=cls.cash,
            number="PAY-002",
            payment_date=d2,
            amount=Decimal("700"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _list(self, path):
        resp = self.client.get(path)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data["results"] if isinstance(resp.data, dict) else resp.data

    def _numbers(self, rows):
        return {r["number"] for r in rows}

    # -- أوامر الشراء ---------------------------------------------------------
    def test_order_search_status_dates(self):
        rows = self._list(f"/api/purchasing/orders/{self.qs}&search=PO-002")
        self.assertEqual(self._numbers(rows), {"PO-002"})
        rows = self._list(f"/api/purchasing/orders/{self.qs}&search=مورّد أول")
        self.assertEqual(self._numbers(rows), {"PO-001"})
        rows = self._list(f"/api/purchasing/orders/{self.qs}&status=APPROVED")
        self.assertEqual(self._numbers(rows), {"PO-002"})
        rows = self._list(f"/api/purchasing/orders/{self.qs}&date_from=2026-02-01&date_to=2026-02-28")
        self.assertEqual(self._numbers(rows), {"PO-002"})
        rows = self._list(
            f"/api/purchasing/orders/{self.qs}&search=مورّد ثان&status=APPROVED&date_from=2026-02-01&date_to=2026-02-28"
        )
        self.assertEqual(self._numbers(rows), {"PO-002"})
        rows = self._list(f"/api/purchasing/orders/{self.qs}&search=ZZZNOTFOUND")
        self.assertEqual(rows, [])

    # -- فواتير الشراء --------------------------------------------------------
    def test_invoice_search_status_dates(self):
        rows = self._list(f"/api/purchasing/invoices/{self.qs}&search=PI-003")
        self.assertEqual(self._numbers(rows), {"PI-003"})
        rows = self._list(f"/api/purchasing/invoices/{self.qs}&search=مورّد أول")
        self.assertEqual(self._numbers(rows), {"PI-001", "PI-003"})
        rows = self._list(f"/api/purchasing/invoices/{self.qs}&status=POSTED")
        self.assertEqual(self._numbers(rows), {"PI-002", "PI-003"})
        rows = self._list(f"/api/purchasing/invoices/{self.qs}&date_from=2026-03-01")
        self.assertEqual(self._numbers(rows), {"PI-003"})
        rows = self._list(
            f"/api/purchasing/invoices/{self.qs}&search=مورّد أول&status=POSTED&date_from=2026-03-01&date_to=2026-03-31"
        )
        self.assertEqual(self._numbers(rows), {"PI-003"})
        rows = self._list(f"/api/purchasing/invoices/{self.qs}&search=ZZZNOTFOUND")
        self.assertEqual(rows, [])

    # -- مرتجعات الموردين -----------------------------------------------------
    def test_return_search_status_dates(self):
        rows = self._list(f"/api/purchasing/returns/{self.qs}&search=PR-001")
        self.assertEqual(self._numbers(rows), {"PR-001"})
        rows = self._list(f"/api/purchasing/returns/{self.qs}&search=PI-002")
        self.assertEqual(self._numbers(rows), {"PR-002"})
        rows = self._list(f"/api/purchasing/returns/{self.qs}&status=DRAFT")
        self.assertEqual(self._numbers(rows), {"PR-001"})
        rows = self._list(f"/api/purchasing/returns/{self.qs}&date_from=2026-02-01&date_to=2026-02-28")
        self.assertEqual(self._numbers(rows), {"PR-002"})
        rows = self._list(
            f"/api/purchasing/returns/{self.qs}&search=مورّد ثان&status=POSTED&date_from=2026-02-01&date_to=2026-02-28"
        )
        self.assertEqual(self._numbers(rows), {"PR-002"})
        rows = self._list(f"/api/purchasing/returns/{self.qs}&search=ZZZNOTFOUND")
        self.assertEqual(rows, [])

    # -- مدفوعات الموردين -----------------------------------------------------
    def test_payment_search_and_dates(self):
        rows = self._list(f"/api/purchasing/payments/{self.qs}&search=PAY-002")
        self.assertEqual(self._numbers(rows), {"PAY-002"})
        rows = self._list(f"/api/purchasing/payments/{self.qs}&search=مورّد أول")
        self.assertEqual(self._numbers(rows), {"PAY-001"})
        rows = self._list(f"/api/purchasing/payments/{self.qs}&date_from=2026-01-01&date_to=2026-01-31")
        self.assertEqual(self._numbers(rows), {"PAY-001"})
        rows = self._list(f"/api/purchasing/payments/{self.qs}&search=مورّد ثان&date_from=2026-02-01&date_to=2026-02-28")
        self.assertEqual(self._numbers(rows), {"PAY-002"})
        rows = self._list(f"/api/purchasing/payments/{self.qs}&search=ZZZNOTFOUND")
        self.assertEqual(rows, [])
