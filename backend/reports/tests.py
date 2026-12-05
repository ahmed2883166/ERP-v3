"""اختبارات التقارير: قائمة الدخل والميزانية توازنان، وأعمار الذمم FIFO."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from partners.services import create_customer_with_opening
from purchasing.tests import make_company
from reports.services import (
    ar_aging,
    balance_sheet,
    income_statement,
    sales_by_customer,
    sales_by_period,
    sales_by_product,
    stock_report,
)
from retail.models import Product, SalesInvoice, SalesInvoiceLine, Stock
from retail.services import (
    approve_sales_invoice,
    post_sales_invoice,
    submit_sales_invoice,
)
from retail.tests import make_approver
from treasury.models import TreasuryAccount


class ReportTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل اختبار", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("10000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("20"),
        )
        self.today = datetime.date.today()
        self.first = self.today.replace(day=1)

    def _sell(self, qty="4", date=None):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=f"INV-{qty}-{date or self.today}",
            invoice_date=date or self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        submit_sales_invoice(invoice, user=self.user)
        approve_sales_invoice(invoice, user=self.approver)
        post_sales_invoice(invoice, created_by=self.user)
        return invoice

    def test_income_statement_balances(self):
        self._sell(qty="4")  # إيراد 400، تكلفة 200
        result = income_statement(self.company, self.first, self.today)
        self.assertEqual(Decimal(result["revenue"]), Decimal("400.00"))
        self.assertEqual(Decimal(result["cogs"]), Decimal("200.00"))
        self.assertEqual(Decimal(result["gross_profit"]), Decimal("200.00"))
        self.assertEqual(Decimal(result["net_income"]), Decimal("200.00"))

    def test_balance_sheet_balances(self):
        # استلام 20 @ 50 عبر فاتورة شراء أولًا حتى يكون المخزون في الدفاتر
        # (Dr مخزون 1000 / Cr مورّد 1000)، ثم بيع 4.
        from partners.services import create_supplier_with_opening
        from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
        from purchasing.services import post_purchase_invoice

        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        Stock.objects.filter(branch=self.branch, product=self.product).delete()
        invoice = PurchaseInvoice.objects.create(
            company=self.company, branch=self.branch, supplier=supplier, number="PI-BS", invoice_date=self.today
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("20"),
            unit_cost=Decimal("50"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        self._sell(qty="4")
        result = balance_sheet(self.company, self.today)
        # أصول: مخزون 800 + عملاء 400 = 1200
        # خصوم: مورّد 1000 — حقوق: صافي ربح 200 → 1200 = 1000 + 200
        self.assertTrue(result["balanced"], result)
        self.assertEqual(Decimal(result["difference"]), Decimal("0.00"))
        self.assertEqual(Decimal(result["assets"]), Decimal("1200.00"))
        self.assertEqual(Decimal(result["liabilities"]), Decimal("1000.00"))
        self.assertEqual(Decimal(result["net_income"]), Decimal("200.00"))

    def test_balance_sheet_endpoint(self):
        self._sell(qty="2")
        resp = self.client.get("/api/reports/balance-sheet/", {"company": self.company.pk, "as_of": str(self.today)})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["balanced"])

    def test_ar_aging_fifo_allocation(self):
        old_date = self.today - datetime.timedelta(days=45)
        new_date = self.today - datetime.timedelta(days=5)
        self._sell(qty="2", date=old_date)  # 200 قبل 45 يومًا
        self._sell(qty="3", date=new_date)  # 300 قبل 5 أيام
        # تحصيل 250: يغطي القديمة (200) + 50 من الجديدة
        from retail.services import create_customer_receipt

        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            receipt_date=self.today,
            amount=Decimal("250"),
            created_by=self.user,
        )
        result = ar_aging(self.company, self.today)
        self.assertEqual(Decimal(result["total"]), Decimal("250.00"))
        self.assertEqual(Decimal(result["buckets"]["current"]), Decimal("250.00"))
        self.assertEqual(Decimal(result["buckets"]["31_60"]), Decimal("0.00"))
        self.assertEqual(len(result["customers"]), 1)

    def test_sales_by_product(self):
        self._sell(qty="4")
        result = sales_by_product(self.company, self.first, self.today)
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertEqual(Decimal(row["revenue"]), Decimal("400.00"))
        self.assertEqual(Decimal(row["cogs"]), Decimal("200.00"))
        self.assertEqual(Decimal(row["gross_profit"]), Decimal("200.00"))
        self.assertEqual(Decimal(result["total_revenue"]), Decimal("400.00"))

    def test_sales_by_customer_and_period(self):
        self._sell(qty="4")
        by_customer = sales_by_customer(self.company, self.first, self.today)
        self.assertEqual(len(by_customer["rows"]), 1)
        self.assertEqual(Decimal(by_customer["rows"][0]["net_sales"]), Decimal("400.00"))
        by_period = sales_by_period(self.company, self.first, self.today, group="month")
        self.assertEqual(len(by_period["rows"]), 1)
        self.assertEqual(Decimal(by_period["rows"][0]["total"]), Decimal("400.00"))
        by_day = sales_by_period(self.company, self.first, self.today, group="day")
        self.assertEqual(len(by_day["rows"]), 1)

    def test_stock_report_valuation(self):
        result = stock_report(self.company)
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertEqual(Decimal(row["quantity"]), Decimal("20"))
        # 20 × 50 (FIFO — لا طبقات، fallback سعر الشراء)
        self.assertEqual(Decimal(row["value"]), Decimal("1000.00"))
        self.assertEqual(Decimal(result["total_value"]), Decimal("1000.00"))
        self.assertFalse(row["low_stock"])

    def test_reports_endpoints(self):
        self._sell(qty="2")
        for path in (
            "income-statement",
            "ar-aging",
            "sales-by-product",
            "sales-by-customer",
            "sales-by-period",
            "stock",
        ):
            resp = self.client.get(
                f"/api/reports/{path}/",
                {
                    "company": self.company.pk,
                    "date_from": str(self.first),
                    "date_to": str(self.today),
                    "as_of": str(self.today),
                },
            )
            self.assertEqual(resp.status_code, 200, (path, resp.content))
