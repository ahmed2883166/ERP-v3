"""اختبارات بحث وفلترة قوائم التجزئة (?search= و ?status= و ?date_from/?date_to=)."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import (
    CustomerReceipt,
    Product,
    SalesInvoice,
    SalesOrder,
    SalesReturn,
    Stock,
)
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


class RetailSearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.qs = f"?company={cls.company.pk}"
        cls.cust_a = create_customer_with_opening(company=cls.company, name="عميل اختبار", opening_balance=0)
        cls.cust_b = create_customer_with_opening(company=cls.company, name="عميل آخر", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        cls.prod_a = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            barcode="111",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
        )
        cls.prod_b = Product.objects.create(
            company=cls.company,
            name="صنف ب",
            sku="B2",
            barcode="222",
            purchase_price=Decimal("60"),
            sale_price=Decimal("120"),
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.prod_a, quantity=Decimal("10"))
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.prod_b, quantity=Decimal("5"))
        d1 = datetime.date(2026, 1, 10)
        d2 = datetime.date(2026, 2, 15)
        d3 = datetime.date(2026, 3, 20)
        cls.inv1 = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.cust_a,
            number="INV-001",
            invoice_date=d1,
            status=SalesInvoice.Status.DRAFT,
        )
        cls.inv2 = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.cust_b,
            number="INV-002",
            invoice_date=d2,
            status=SalesInvoice.Status.POSTED,
        )
        cls.inv3 = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.cust_a,
            number="INV-003",
            invoice_date=d3,
            status=SalesInvoice.Status.POSTED,
        )
        cls.ord1 = SalesOrder.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.cust_a,
            number="SO-001",
            order_date=d1,
            status=SalesOrder.Status.DRAFT,
        )
        cls.ord2 = SalesOrder.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.cust_b,
            number="SO-002",
            order_date=d2,
            status=SalesOrder.Status.CONFIRMED,
        )
        cls.ret1 = SalesReturn.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.cust_a,
            number="SR-001",
            return_date=d1,
            status=SalesReturn.Status.DRAFT,
        )
        cls.ret2 = SalesReturn.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.cust_b,
            number="SR-002",
            return_date=d2,
            status=SalesReturn.Status.POSTED,
        )
        cls.rc1 = CustomerReceipt.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.cust_a,
            treasury_account=cls.cash,
            number="RC-001",
            receipt_date=d1,
            amount=Decimal("100"),
        )
        cls.rc2 = CustomerReceipt.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.cust_b,
            treasury_account=cls.cash,
            number="RC-002",
            receipt_date=d2,
            amount=Decimal("200"),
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

    # -- المنتجات -----------------------------------------------------------
    def test_product_search_by_name_sku_barcode(self):
        rows = self._list(f"/api/retail/products/{self.qs}&search=صنف أ")
        self.assertEqual({r["sku"] for r in rows}, {"A1"})
        rows = self._list(f"/api/retail/products/{self.qs}&search=B2")
        self.assertEqual({r["sku"] for r in rows}, {"B2"})
        rows = self._list(f"/api/retail/products/{self.qs}&search=111")
        self.assertEqual({r["sku"] for r in rows}, {"A1"})

    def test_product_search_empty(self):
        rows = self._list(f"/api/retail/products/{self.qs}&search=ZZZNOTFOUND")
        self.assertEqual(rows, [])

    def test_product_barcode_exact_still_works(self):
        rows = self._list(f"/api/retail/products/{self.qs}&barcode=222")
        self.assertEqual({r["sku"] for r in rows}, {"B2"})

    # -- المخزون ------------------------------------------------------------
    def test_stock_search_by_product(self):
        rows = self._list(f"/api/retail/stock/{self.qs}&search=صنف ب")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["product_name"], "صنف ب")
        rows = self._list(f"/api/retail/stock/{self.qs}&search=A1")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["product_name"], "صنف أ")

    def test_stock_search_empty(self):
        rows = self._list(f"/api/retail/stock/{self.qs}&search=ZZZNOTFOUND")
        self.assertEqual(rows, [])

    # -- فواتير المبيعات -----------------------------------------------------
    def test_invoice_search_by_number_and_customer(self):
        rows = self._list(f"/api/retail/invoices/{self.qs}&search=INV-002")
        self.assertEqual(self._numbers(rows), {"INV-002"})
        rows = self._list(f"/api/retail/invoices/{self.qs}&search=عميل اختبار")
        self.assertEqual(self._numbers(rows), {"INV-001", "INV-003"})

    def test_invoice_status_filter(self):
        rows = self._list(f"/api/retail/invoices/{self.qs}&status=POSTED")
        self.assertEqual(self._numbers(rows), {"INV-002", "INV-003"})
        rows = self._list(f"/api/retail/invoices/{self.qs}&status=DRAFT")
        self.assertEqual(self._numbers(rows), {"INV-001"})

    def test_invoice_date_range(self):
        rows = self._list(f"/api/retail/invoices/{self.qs}&date_from=2026-02-01&date_to=2026-02-28")
        self.assertEqual(self._numbers(rows), {"INV-002"})
        rows = self._list(f"/api/retail/invoices/{self.qs}&date_from=2026-03-01")
        self.assertEqual(self._numbers(rows), {"INV-003"})

    def test_invoice_combined_search_status_dates(self):
        rows = self._list(
            f"/api/retail/invoices/{self.qs}&search=عميل اختبار&status=POSTED&date_from=2026-03-01&date_to=2026-03-31"
        )
        self.assertEqual(self._numbers(rows), {"INV-003"})

    def test_invoice_search_empty(self):
        rows = self._list(f"/api/retail/invoices/{self.qs}&search=ZZZNOTFOUND")
        self.assertEqual(rows, [])

    # -- أوامر البيع ---------------------------------------------------------
    def test_order_search_status_dates(self):
        rows = self._list(f"/api/retail/orders/{self.qs}&search=SO-001")
        self.assertEqual(self._numbers(rows), {"SO-001"})
        rows = self._list(f"/api/retail/orders/{self.qs}&status=CONFIRMED")
        self.assertEqual(self._numbers(rows), {"SO-002"})
        rows = self._list(f"/api/retail/orders/{self.qs}&date_from=2026-02-01&date_to=2026-02-28")
        self.assertEqual(self._numbers(rows), {"SO-002"})
        rows = self._list(
            f"/api/retail/orders/{self.qs}&search=عميل آخر&status=CONFIRMED&date_from=2026-02-01&date_to=2026-02-28"
        )
        self.assertEqual(self._numbers(rows), {"SO-002"})

    def test_order_search_empty(self):
        rows = self._list(f"/api/retail/orders/{self.qs}&search=ZZZNOTFOUND")
        self.assertEqual(rows, [])

    # -- مرتجعات المبيعات ----------------------------------------------------
    def test_return_search_status_dates(self):
        rows = self._list(f"/api/retail/returns/{self.qs}&search=SR-002")
        self.assertEqual(self._numbers(rows), {"SR-002"})
        rows = self._list(f"/api/retail/returns/{self.qs}&search=INV-002")
        # مرتجع بلا فاتورة أصلية — لا نتيجة هنا؛ البحث برقم المرتجع نفسه يعمل
        self.assertEqual(rows, [])
        rows = self._list(f"/api/retail/returns/{self.qs}&status=POSTED")
        self.assertEqual(self._numbers(rows), {"SR-002"})
        rows = self._list(f"/api/retail/returns/{self.qs}&date_from=2026-01-01&date_to=2026-01-31")
        self.assertEqual(self._numbers(rows), {"SR-001"})
        rows = self._list(
            f"/api/retail/returns/{self.qs}&search=عميل آخر&status=POSTED&date_from=2026-02-01&date_to=2026-02-28"
        )
        self.assertEqual(self._numbers(rows), {"SR-002"})

    # -- إيصالات العملاء -----------------------------------------------------
    def test_receipt_search_and_dates(self):
        rows = self._list(f"/api/retail/customer-receipts/{self.qs}&search=RC-001")
        self.assertEqual(self._numbers(rows), {"RC-001"})
        rows = self._list(f"/api/retail/customer-receipts/{self.qs}&search=عميل آخر")
        self.assertEqual(self._numbers(rows), {"RC-002"})
        rows = self._list(f"/api/retail/customer-receipts/{self.qs}&date_from=2026-02-01&date_to=2026-02-28")
        self.assertEqual(self._numbers(rows), {"RC-002"})
        rows = self._list(f"/api/retail/customer-receipts/{self.qs}&search=ZZZNOTFOUND")
        self.assertEqual(rows, [])
