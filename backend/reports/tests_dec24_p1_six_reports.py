"""البنود الستة الناقصة (P1) — البيانات مسجَّلة، والناقص هو التقرير وحده.

لكل بند هنا أربعة حراس:
1. الإجمالي = مجموع الصفوف بالقرش (لا إجمالي محسوب بقاعدة ثانية).
2. المسار مسجَّل في REPORT_SPECS ويُصدَّر من نفس نتيجة الشاشة.
3. قراءة فقط: لا INSERT/UPDATE/DELETE أثناء بناء التقرير.
4. سقف استعلامات لا يتبع عدد الصفوف + سقف زمني — «أهم حاجة مش عاوز بطء».

البنود: ربحية الفاتورة · الأصناف الراكدة · الدورانات ورأس المال العامل ·
كمية الطلب المقترحة · وردية POS (Z) · تقارير المطاعم (إيراد فقط).
"""

import datetime
import time
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.services import get_account
from core.models import User
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseOrder, PurchaseOrderLine
from purchasing.tests import make_company
from reports.export_specs import REPORT_SPECS, build_document
from reports.services import (
    dead_stock_report,
    inventory_turnover_report,
    reorder_suggestions_report,
    sales_by_invoice,
    working_capital_report,
)
from restaurant.models import MenuItem
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesPayment, Stock
from retail.services import z_report
from treasury.models import TreasuryAccount
from warehouses.models import Warehouse

WRITE_KEYWORDS = ("INSERT INTO", "UPDATE ", "DELETE FROM")

# سقوف الاستعلامات: عدد ثابت لا يتبع عدد الصفوف. القيمة المقاسة في
# الاختبار نفسه (لأن كل زيادة مستقبلية مشروعة تُسجَّل هنا مع سببها).
# الأرقام المقاسة (٢٤/١٢) على شركة بثلاثة أصناف ثم بضعف الفواتير و+٨
# أصناف: العدد لم يتغيّر — أي أنه ثابت لا يتبع الصفوف. أي زيادة لاحقة
# تفشل هنا وتُسجَّل بسببها بدل أن تمر صامتة.
QUERY_CAPS = {
    "sales-by-invoice": 2,
    "dead-stock": 5,
    # ٥٦ = ٥٥ + استعلام ثابت واحد من تقسيم المصروفات (٢٨/١٢): أكواد
    # حساب الإهلاك المربوط (الأصول/الفئات) — لا يتبع عدد الأصناف.
    # ٥٧ = ٥٦ + استعلام ثابت واحد من ربط ١١٠٠/٢٠٠٠ بإعدادات الشركة (بند ٤):
    # قراءة ربط حسابي المراقبة مرة واحدة لكل تقرير (select_related على
    # الإعدادات)، لا تتبع عدد الأصناف ولا الفواتير — الحارس على الثبات
    # (مقارنة المرحلتين) باقٍ كما هو، والسقف وحده تحرّك.
    # ٦٠ = ٥٧ + ٣ استعلامات ثابتة من قراءة الحسابات المربوطة بدل الأكواد
    # المحفورة في مسار دوران المخزون (دفعة ٣١/١٢: تقارير تقرأ الروابط).
    # أُكِّد أنها ثابتة: نفس العدد قبل وبعد مضاعفة الفواتير والأصناف في
    # المرحلة الثانية من هذا الاختبار — الحارس على الثبات باقٍ كما هو.
    "inventory-turnover": 60,
    # ٣٨ = ٣٦ + استعلامين ثابتين من تقسيم المصروفات (٢٨/١٢). أُكِّد أنهما
    # ثابتان لا يتبعان الصفوف: نفس العدد قبل وبعد مضاعفة الفواتير والأصناف
    # (المرحلة الثانية من هذا الاختبار تقارن بالـbaseline).
    # ٣٩ = ٣٨ + استعلام ثابت واحد لربط حسابي المراقبة (بند ٤): يُقرأ مرة
    # واحدة لتقرير رأس المال العامل (فترتان)، لا يتبع عدد الصفوف.
    # ٤٥ = ٣٩ + ٦ استعلامات ثابتة من قراءة الحسابات المربوطة بدل الأكواد
    # المحفورة في مسار رأس المال العامل (دفعة ٣١/١٢). أُكِّد ثباتها بنفس
    # طريقة المرحلة الثانية (مضاعفة الصفوف لا تغيّر العدد)، والحارس على
    # الثبات باقٍ كما هو.
    "working-capital": 45,
    "reorder-suggestions": 6,
    "z-report": 6,
}
TIME_CAP_SECONDS = 1.5


def _sum(rows, key):
    return sum((Decimal(str(row.get(key) or "0")) for row in rows), Decimal("0"))


class P1ReportsBase(TestCase):
    """شركة ببيانات كافية لكل بند: أصناف، مخزون، فواتير، دفعات، أوامر شراء."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.admin = User.objects.create_user(
            username="p1-admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        self.admin.is_superuser = True
        self.admin.save(update_fields=["is_superuser"])
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.today = timezone.localdate()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="P1-WH", name="رئيسي", is_default=True
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق P1",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك P1",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            current_balance=Decimal("0"),
        )
        self.customer = create_customer_with_opening(company=self.company, name="عميل P1", opening_balance=0)
        self.fast = self._product("P1-FAST", reorder_level="0")
        self.slow = self._product("P1-SLOW", reorder_level="0")
        self.low = self._product("P1-LOW", reorder_level="10", purchase_price="50")
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.fast,
            quantity=Decimal("100"),
            unit_cost=Decimal("10"),
            warehouse=self.warehouse,
            source_type="opening",
            source_id="P1-OPEN-1",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.slow,
            quantity=Decimal("20"),
            unit_cost=Decimal("30"),
            warehouse=self.warehouse,
            source_type="opening",
            source_id="P1-OPEN-2",
        )
        # صنف تحت حد الطلب: 3 في الفرع، حد الطلب 10، ووارد 4 من أمر شراء معتمد.
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=self.warehouse,
            product=self.low,
            quantity=Decimal("3"),
        )
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=create_supplier_with_opening(company=self.company, name="مورّد P1", opening_balance=Decimal("0")),
            order_date=self.today,
            status=PurchaseOrder.Status.APPROVED,
        )
        PurchaseOrderLine.objects.create(
            order=order,
            product=self.low,
            quantity=Decimal("4"),
            received_quantity=Decimal("0"),
            unit_cost=Decimal("50"),
        )

    def _product(self, sku, *, reorder_level="0", purchase_price="10"):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal(purchase_price),
            sale_price=Decimal("20"),
            reorder_level=Decimal(reorder_level),
        )

    def _invoice(self, number, day, product, quantity, price, cogs):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=day,
            status=SalesInvoice.Status.POSTED,
            currency=self.company.currency,
            exchange_rate=Decimal("1"),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal(quantity),
            unit_price=Decimal(price),
            tax_rate=Decimal("14"),
            cogs_amount=Decimal(cogs),
        )
        net = Decimal(quantity) * Decimal(price)
        tax = (net * Decimal("0.14")).quantize(Decimal("0.01"))
        invoice.subtotal = net
        invoice.tax_total = tax
        invoice.total = net + tax
        invoice.save(update_fields=["subtotal", "tax_total", "total"])
        return invoice


class InvoiceProfitabilityTests(P1ReportsBase):
    """بند ١: ربح كل فاتورة بيع."""

    def setUp(self):
        super().setUp()
        self.first = self._invoice("P1-1", self.today, self.fast, "10", "20", "100")
        self.second = self._invoice("P1-2", self.today, self.fast, "5", "20", "80")

    def test_total_gross_profit_equals_sum_of_rows(self):
        report = sales_by_invoice(self.company, self.today, self.today)
        rows = report["rows"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(Decimal(report["total_net_sales"]), _sum(rows, "net_sales"))
        self.assertEqual(Decimal(report["total_cogs"]), _sum(rows, "cogs"))
        self.assertEqual(Decimal(report["total_gross_profit"]), _sum(rows, "gross_profit"))
        # 300 صافي − 180 تكلفة = 120 ربح.
        self.assertEqual(report["total_gross_profit"], "120.00")

    def test_endpoint_serves_the_same_numbers_and_exports_them(self):
        url = reverse("sales-by-invoice")
        response = self.client.get(url, {"date_from": str(self.today), "date_to": str(self.today)})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["total_gross_profit"], "120.00")
        self.assertIn("sales-by-invoice", REPORT_SPECS)
        document = build_document("sales-by-invoice", response.json())
        self.assertEqual(document.sections[0].totals["gross_profit"], "120.00")
        exported = self.client.get(url, {"date_from": str(self.today), "date_to": str(self.today), "export": "csv"})
        self.assertEqual(exported.status_code, 200)
        self.assertEqual(exported["X-Report-Export"], "sales-by-invoice")


class DeadStockTests(P1ReportsBase):
    """بند ٩: الأصناف الراكدة."""

    def test_total_value_equals_sum_of_rows(self):
        report = dead_stock_report(self.company, days=90, as_of=self.today)
        self.assertEqual(report["count"], len(report["rows"]))
        self.assertEqual(Decimal(report["total_value"]), _sum(report["rows"], "value"))
        self.assertEqual(Decimal(report["total_quantity"]), _sum(report["rows"], "quantity"))
        self.assertIn("dead-stock", REPORT_SPECS)

    def test_endpoint_is_registered(self):
        self.assertEqual(reverse("dead-stock"), "/api/reports/dead-stock/")


class TurnoverAndWorkingCapitalTests(P1ReportsBase):
    """بند ١٠: الدورانات ورأس المال العامل."""

    def test_item_turnover_totals_equal_sum_of_rows(self):
        period_from = self.today - datetime.timedelta(days=30)
        report = inventory_turnover_report(self.company, period_from, self.today)
        self.assertEqual(Decimal(report["item_totals"]["cogs"]), _sum(report["rows"], "cogs"))
        self.assertEqual(Decimal(report["item_totals"]["average_inventory"]), _sum(report["rows"], "average_value"))
        self.assertIn("inventory-turnover", REPORT_SPECS)

    def test_working_capital_sides_equal_sum_of_rows(self):
        report = working_capital_report(self.company, self.today)
        assets = [row for row in report["rows"] if row.get("side") == "asset"]
        liabilities = [row for row in report["rows"] if row.get("side") == "liability"]
        self.assertEqual(Decimal(report["current_assets"]), _sum(assets, "amount"))
        self.assertEqual(Decimal(report["current_liabilities"]), _sum(liabilities, "amount"))
        self.assertEqual(
            Decimal(report["working_capital"]),
            Decimal(report["current_assets"]) - Decimal(report["current_liabilities"]),
        )
        self.assertIn("working-capital", REPORT_SPECS)


class ReorderSuggestionTests(P1ReportsBase):
    """بند ١١: كمية الطلب المقترحة — صف واحد لكل صنف/فرع."""

    def test_quantities_and_totals(self):
        report = reorder_suggestions_report(self.company)
        self.assertEqual(report["count"], 1, report["rows"])
        row = report["rows"][0]
        self.assertEqual(Decimal(row["suggested_quantity"]), Decimal("7"))  # 10 − 3
        self.assertEqual(Decimal(row["incoming_quantity"]), Decimal("4"))
        self.assertEqual(Decimal(row["net_suggested_quantity"]), Decimal("3"))  # 7 − 4
        self.assertEqual(Decimal(report["total_suggested_quantity"]), _sum(report["rows"], "suggested_quantity"))
        self.assertEqual(Decimal(report["total_net_quantity"]), _sum(report["rows"], "net_suggested_quantity"))
        self.assertEqual(Decimal(report["total_estimated_value"]), _sum(report["rows"], "estimated_value"))
        # 3 × 50 = 150 قيمة شراء تقديرية.
        self.assertEqual(report["total_estimated_value"], "150.00")

    def test_endpoint_and_export_spec_are_registered(self):
        self.assertEqual(reverse("reorder-suggestions"), "/api/reports/reorder-suggestions/")
        self.assertIn("reorder-suggestions", REPORT_SPECS)
        response = self.client.get(reverse("reorder-suggestions"))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Decimal(str(response.json()["total_net_quantity"])), Decimal("3"))


class ZReportTests(P1ReportsBase):
    """بند ١٢: وردية POS (Z) — إجمالي اليوم من المستندات والدفعات نفسها."""

    def setUp(self):
        super().setUp()
        self.invoice = self._invoice("P1-Z-1", self.today, self.fast, "10", "20", "100")
        SalesPayment.objects.create(
            invoice=self.invoice,
            treasury_account=self.cash,
            amount=Decimal("114"),
            payment_date=self.today,
        )

    def test_totals_tie_to_the_days_documents(self):
        report = z_report(company=self.company, branch=self.branch, report_date=self.today)
        self.assertEqual(Decimal(report["sales_total"]), Decimal("228.00"))
        self.assertEqual(report["sales_count"], 1)
        self.assertEqual(Decimal(report["cash_total"]), Decimal("114.00"))
        self.assertEqual(Decimal(report["net_cash"]), Decimal("114.00"))
        self.assertEqual(Decimal(report["net_total"]), Decimal("228.00"))
        self.assertIn("z-report", REPORT_SPECS)

    def test_endpoint_serves_and_exports(self):
        url = reverse("z-report")
        response = self.client.get(url, {"branch": self.branch.pk, "date": str(self.today)})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Decimal(str(response.json()["sales_total"])), Decimal("228.00"))
        exported = self.client.get(url, {"branch": self.branch.pk, "date": str(self.today), "export": "csv"})
        self.assertEqual(exported.status_code, 200)
        self.assertEqual(exported["X-Report-Export"], "z-report")


class RestaurantRevenueTests(TestCase):
    """بند ١٣: تقارير المطاعم (إيراد فقط) — الإجمالي = مجموع الأيام."""

    def setUp(self):
        from restaurant.tests import make_company as restaurant_company

        self.company, self.branch, self.user = restaurant_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        MenuItem.objects.create(company=self.company, name="كولا", price=Decimal("100"), category="مشروبات")

    def _paid_order(self):
        created = self.client.post(
            "/api/restaurant/orders/",
            {
                "table_number": "T1",
                "lines": [
                    {
                        "menu_item": MenuItem.objects.get(company=self.company).pk,
                        "description": "كولا",
                        "quantity": "2",
                        "unit_price": "100",
                        "tax_rate": "14",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        paid = self.client.patch(f"/api/restaurant/orders/{created.data['id']}/", {"status": "PAID"}, format="json")
        self.assertEqual(paid.status_code, 200, paid.content)

    def test_totals_equal_sum_of_days_and_report_is_revenue_only(self):
        self._paid_order()
        response = self.client.get("/api/restaurant/orders/activity/")
        self.assertEqual(response.status_code, 200, response.content)
        payload = response.json()
        self.assertEqual(Decimal(payload["totals"]["total"]), _sum(payload["days"], "total"))
        self.assertEqual(Decimal(payload["totals"]["net_total"]), _sum(payload["days"], "net_total"))
        self.assertEqual(Decimal(payload["totals"]["tax"]), _sum(payload["days"], "tax"))
        # إيراد فقط: لا تكلفة بضاعة ولا هامش، والتقرير يقولها صراحةً.
        self.assertFalse(payload["cogs_computed"])
        self.assertTrue(payload["cost_note"])
        self.assertTrue(payload["matches_ledger"])
        self.assertIn("restaurant-activity", REPORT_SPECS)

    def test_endpoint_exports(self):
        self._paid_order()
        exported = self.client.get("/api/restaurant/orders/activity/", {"export": "csv"})
        self.assertEqual(exported.status_code, 200)
        self.assertEqual(exported["X-Report-Export"], "restaurant-activity")


class ReadOnlyAndPerformanceTests(P1ReportsBase):
    """قراءة فقط + سقف استعلامات لا يتبع عدد الصفوف + سقف زمني."""

    def _seed_invoices(self, start, count):
        for index in range(count):
            self._invoice(f"P1-PERF-{start + index}", self.today, self.fast, "1", "20", "10")

    def _measure(self, func):
        with CaptureQueriesContext(connection) as ctx:
            started = time.perf_counter()
            payload = func()
            elapsed = time.perf_counter() - started
        writes = [q["sql"] for q in ctx.captured_queries if any(word in q["sql"].upper() for word in WRITE_KEYWORDS)]
        return len(ctx.captured_queries), elapsed, writes, payload

    def _reports(self):
        period_from = self.today - datetime.timedelta(days=30)
        return {
            "sales-by-invoice": lambda: sales_by_invoice(self.company, period_from, self.today),
            "dead-stock": lambda: dead_stock_report(self.company, days=90, as_of=self.today),
            "inventory-turnover": lambda: inventory_turnover_report(self.company, period_from, self.today),
            "working-capital": lambda: working_capital_report(self.company, self.today),
            "reorder-suggestions": lambda: reorder_suggestions_report(self.company),
            "z-report": lambda: z_report(company=self.company, branch=self.branch, report_date=self.today),
        }

    def test_query_counts_are_bounded_and_do_not_grow_with_rows(self):
        self._seed_invoices(0, 10)
        baseline = {}
        for key, func in self._reports().items():
            count, elapsed, writes, _ = self._measure(func)
            baseline[key] = count
            self.assertEqual(writes, [], f"{key} كتب في قاعدة البيانات — التقارير قراءة فقط")
            self.assertLessEqual(count, QUERY_CAPS[key], f"{key}: {count} استعلامًا")
            self.assertLess(elapsed, TIME_CAP_SECONDS, f"{key} استغرق {elapsed:.3f} ثانية")
        # ضعف الصفوف: نفس عدد الاستعلامات (لا N+1)، والزمن لا يقفز.
        self._seed_invoices(10, 10)
        for index in range(8):
            product = self._product(f"P1-GROW-{index}")
            receive_stock(
                company=self.company,
                branch=self.branch,
                product=product,
                quantity=Decimal("5"),
                unit_cost=Decimal("7"),
                warehouse=self.warehouse,
                source_type="opening",
                source_id=f"P1-GROW-{index}",
            )
        for key, func in self._reports().items():
            count, elapsed, writes, _ = self._measure(func)
            self.assertEqual(count, baseline[key], f"{key}: عدد الاستعلامات نما مع الصفوف")
            self.assertLess(elapsed, TIME_CAP_SECONDS, f"{key} استغرق {elapsed:.3f} ثانية")
